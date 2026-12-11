"""UI Automator helpers for toggling switches in the Settings app.

A user turns Wi-Fi off by opening Settings and tapping a switch, not by
typing ``svc wifi disable``. These helpers do exactly what the user does,
through UI Automator (uiautomator2), so the test covers the whole path:
Settings UI -> framework service -> radio.

Finding "the" switch is the hard part, because Settings looks different on
every Android version and OEM skin. We try, in order:
  1. the switch to the RIGHT of the label (classic preference row),
  2. the page's main on/off bar ("Use Wi-Fi", resource id ...switch_widget),
  3. the first checkable widget on the page.

Bluetooth moved on Android 15+: the BLUETOOTH_SETTINGS intent now opens the
"Connected devices" page, which has no switch. open_bluetooth_page() then
walks the same path a user takes: Connection preferences -> Bluetooth.
"""
from __future__ import annotations

import re
from typing import Optional

from framework.waits import wait_until

WIFI_LABEL = r"(?i)^(use )?wi.?fi$"            # "Wi-Fi" often uses a NON-BREAKING hyphen
BLUETOOTH_LABEL = r"(?i)^(use )?bluetooth$"
CONNECTION_PREFS_LABEL = r"(?i)^connection preferences$"
BLUETOOTH_ITEM_LABEL = r"(?i)^bluetooth$"
WIFI_SETTINGS = "android.settings.WIFI_SETTINGS"
BLUETOOTH_SETTINGS = "android.settings.BLUETOOTH_SETTINGS"


def open_settings_page(adb, ui, action: str, timeout: float = 10) -> None:
    adb.shell(f"am start -W -S -a {action}")
    assert ui(packageName="com.android.settings").wait(timeout=timeout), f"Settings page {action} did not open"


def visible_texts(ui, limit: int = 25) -> list[str]:
    """Texts / content descriptions on screen: put into error messages so a
    failure on an unknown Settings layout explains itself."""
    try:
        xml = ui.dump_hierarchy()
    except Exception:  # noqa: BLE001 - diagnostics must never hide the real error
        return []
    found = []
    for m in re.finditer(r'(?:text|content-desc)="([^"]+)"', xml):
        if m.group(1) not in found:
            found.append(m.group(1))
    return found[:limit]


def tap_text(ui, regex: str, timeout: float = 10) -> None:
    """Tap the element whose text matches ``regex``, scrolling down to it if needed."""
    target = ui(textMatches=regex)
    if not target.wait(timeout=timeout / 2):
        try:
            ui(scrollable=True).scroll.to(textMatches=regex)
        except Exception:  # noqa: BLE001 - page may not be scrollable
            pass
        if not target.wait(timeout=timeout / 2):
            raise TimeoutError(f"no element with text {regex} on screen; visible: {visible_texts(ui)}")
    target.click()


def find_switch(ui, label_regex: str, timeout: float = 10):
    """Return the UiObject of the on/off switch for ``label_regex``, or raise."""
    def locate():
        label = ui(textMatches=label_regex)
        if label.exists:
            beside = label.right(checkable=True)
            if beside is not None and beside.exists:
                return beside
        main = ui(resourceIdMatches=r".*:id/switch_widget")
        if main.exists:
            return main
        any_switch = ui(checkable=True)
        if any_switch.exists:
            return any_switch
        return None

    try:
        return wait_until(locate, timeout=timeout, interval=0.5,
                          message=f"no switch found for {label_regex} on the Settings page")
    except TimeoutError as exc:
        raise TimeoutError(f"{exc}; visible on screen: {visible_texts(ui)}") from None


def open_bluetooth_page(adb, ui, timeout: float = 15) -> None:
    """Open the page that holds the Bluetooth on/off switch, on any Android version."""
    open_settings_page(adb, ui, BLUETOOTH_SETTINGS)
    try:
        find_switch(ui, BLUETOOTH_LABEL, timeout=3)      # Android <= 14: switch is right here
        return
    except TimeoutError:
        pass
    # Android 15+: "Connected devices" page -> Connection preferences -> Bluetooth
    tap_text(ui, CONNECTION_PREFS_LABEL, timeout)
    tap_text(ui, BLUETOOTH_ITEM_LABEL, timeout)
    find_switch(ui, BLUETOOTH_LABEL, timeout)


def is_checked(switch) -> bool:
    return bool(switch.info.get("checked"))


def set_switch(ui, label_regex: str, want_on: bool, timeout: float = 10) -> bool:
    """Tap the switch if needed so it ends up ``want_on``. Returns True if it was tapped."""
    switch = find_switch(ui, label_regex, timeout)
    if is_checked(switch) == want_on:
        return False
    switch.click()
    # Re-find each time: Settings rebuilds the row after a tap, old handles go stale.
    wait_until(lambda: is_checked(find_switch(ui, label_regex)) == want_on, timeout=timeout,
               message=f"switch {label_regex} did not change to {'ON' if want_on else 'OFF'} on screen")
    return True


def switch_state(ui, label_regex: str) -> Optional[bool]:
    try:
        return is_checked(find_switch(ui, label_regex, timeout=5))
    except TimeoutError:
        return None
