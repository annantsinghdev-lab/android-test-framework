"""Device information and device preparation.

* ``build_info``   - which build are we testing? (fingerprint, model, patch...)
* ``prepare``      - make the device deterministic before tests
                     (animations off, screen on, unlocked)
* ``focused_package`` / ``home_package`` - what is on screen right now?
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Optional

from framework.adb import Adb, AdbError
from framework.waits import wait_until

PROP_LINE = re.compile(r"^\[(?P<key>[^\]]+)\]: \[(?P<value>.*)\]$")


def parse_getprop(output: str) -> dict[str, str]:
    """Parse the output of plain ``getprop`` (all properties) into a dict.

    Each line looks like:  ``[ro.product.model]: [Pixel 6]``
    """
    props = {}
    for line in output.splitlines():
        m = PROP_LINE.match(line.strip())
        if m:
            props[m.group("key")] = m.group("value")
    return props


@dataclass
class BuildInfo:
    serial: str
    fingerprint: str
    model: str
    manufacturer: str
    android_version: str
    sdk: int
    security_patch: str
    build_type: str
    is_emulator: bool

    def as_dict(self) -> dict:
        return asdict(self)

    def short(self) -> str:
        kind = "emulator" if self.is_emulator else "device"
        return (f"{self.model} ({kind}) | Android {self.android_version} (API {self.sdk}) | "
                f"patch {self.security_patch} | {self.build_type}")


def is_emulator_props(props: dict[str, str]) -> bool:
    return (
        props.get("ro.kernel.qemu") == "1"
        or props.get("ro.boot.qemu") == "1"
        or props.get("ro.hardware", "") in ("ranchu", "goldfish")
        or "emulator" in props.get("ro.build.fingerprint", "").lower()
        or props.get("ro.product.model", "").startswith("sdk_")
    )


def build_info_from_props(serial: str, props: dict[str, str]) -> BuildInfo:
    try:
        sdk = int(props.get("ro.build.version.sdk", "0"))
    except ValueError:
        sdk = 0
    return BuildInfo(
        serial=serial,
        fingerprint=props.get("ro.build.fingerprint", ""),
        model=props.get("ro.product.model", ""),
        manufacturer=props.get("ro.product.manufacturer", ""),
        android_version=props.get("ro.build.version.release", ""),
        sdk=sdk,
        security_patch=props.get("ro.build.version.security_patch", ""),
        build_type=props.get("ro.build.type", ""),
        is_emulator=is_emulator_props(props),
    )


def build_info(adb: Adb) -> BuildInfo:
    """One ``getprop`` call, parsed -> BuildInfo. Included in every report."""
    return build_info_from_props(adb.serial or "", parse_getprop(adb.shell("getprop")))


def has_feature(adb: Adb, feature: str) -> bool:
    """Does the device declare a hardware feature? e.g. 'android.hardware.bluetooth'."""
    out = adb.shell("pm list features", check=False)
    return f"feature:{feature}" in out.split()


# --------------------------------------------------------------------------- #
# What is on screen?
# --------------------------------------------------------------------------- #
_FOCUS_RE = re.compile(r"mCurrentFocus=Window\{\S+ \S+ ([A-Za-z0-9_.]+)(?:/|\})")
_RESUMED_RE = re.compile(
    r"(?:topResumedActivity|mResumedActivity|ResumedActivity)[=:]\s*ActivityRecord\{\S+ \S+ ([A-Za-z0-9_.]+)/"
)


def parse_focused_package(dumpsys_window: str, dumpsys_activities: str = "") -> Optional[str]:
    """Return the package of the focused window, or the resumed activity as a fallback."""
    m = _FOCUS_RE.search(dumpsys_window)
    if m:
        return m.group(1)
    m = _RESUMED_RE.search(dumpsys_activities)
    return m.group(1) if m else None


def focused_package(adb: Adb) -> Optional[str]:
    window = adb.shell("dumpsys window", check=False)
    pkg = parse_focused_package(window)
    if pkg:
        return pkg
    activities = adb.shell("dumpsys activity activities", check=False)
    return parse_focused_package("", activities)


def parse_resolve_activity(output: str) -> Optional[str]:
    """Last line of ``cmd package resolve-activity --brief`` is 'pkg/activity'."""
    for line in reversed(output.strip().splitlines()):
        line = line.strip()
        if "/" in line:
            return line.split("/", 1)[0]
    return None


def home_package(adb: Adb) -> Optional[str]:
    """Which app is the launcher? Differs between AOSP, Pixel and OEM builds."""
    out = adb.shell(
        "cmd package resolve-activity --brief -a android.intent.action.MAIN "
        "-c android.intent.category.HOME", check=False)
    return parse_resolve_activity(out)


def wait_for_focus(adb: Adb, package: str, timeout: float = 15) -> str:
    return wait_until(lambda: focused_package(adb) == package and package,
                      timeout=timeout, message=f"{package} never got window focus")


# --------------------------------------------------------------------------- #
# Prepare the device for deterministic testing
# --------------------------------------------------------------------------- #
ANIMATION_SETTINGS = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")


def wake_and_unlock(adb: Adb) -> None:
    adb.shell("input keyevent KEYCODE_WAKEUP", check=False)   # turn screen on
    adb.shell("wm dismiss-keyguard", check=False)              # dismiss swipe lock (Android 8+)
    adb.shell("input keyevent 82", check=False)                # MENU: unlocks on older builds


def prepare(adb: Adb) -> dict[str, str]:
    """Disable animations, keep screen on, unlock. Returns old values for restore()."""
    original = {}
    for name in ANIMATION_SETTINGS:
        original[name] = adb.shell(f"settings get global {name}", check=False) or "1"
        adb.shell(f"settings put global {name} 0")
    adb.shell("svc power stayon true", check=False)  # don't sleep while plugged in
    wake_and_unlock(adb)
    return original


def restore(adb: Adb, original: dict[str, str]) -> None:
    for name, value in original.items():
        if value in ("", "null"):
            value = "1"
        try:
            adb.shell(f"settings put global {name} {value}")
        except AdbError:
            pass
