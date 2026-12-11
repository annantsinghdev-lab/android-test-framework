"""Smoke tests: is the device alive and is the build sane?

Smoke tests run first and fast. If they fail, nothing else is worth running.
"""
import re

from framework import device as dev
from framework.waits import wait_until

# brand/product/device:release/build-id/incremental:type/tags
FINGERPRINT_RE = re.compile(r"^[^/]+/[^/]+/[^:]+:[^/]+/[^/]+/[^:]+:[^/]+/[^/]+$")


def test_boot_completed(adb):
    assert adb.getprop("sys.boot_completed") == "1"


def test_build_fingerprint_present_and_well_formed(build):
    assert build.fingerprint, "ro.build.fingerprint is empty"
    assert FINGERPRINT_RE.match(build.fingerprint), f"unexpected fingerprint format: {build.fingerprint}"


def test_security_patch_level_present(build):
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", build.security_patch), \
        f"ro.build.version.security_patch missing/invalid: {build.security_patch!r}"


def test_system_server_running(adb):
    """system_server hosts almost every framework service. No system_server = no Android."""
    pid = adb.shell("pidof system_server", check=False)
    assert pid.strip().isdigit(), "system_server is not running"


def test_core_system_services_registered(adb):
    services = adb.shell("service list")
    for name in ("activity", "package", "window", "power"):
        assert re.search(rf"\t{name}: \[", services), f"system service '{name}' not registered"


def test_home_screen_focused_after_home_key(adb):
    launcher = dev.home_package(adb)
    assert launcher, "could not resolve the HOME activity"
    adb.shell("input keyevent 3")  # KEYCODE_HOME
    wait_until(lambda: dev.focused_package(adb) == launcher, timeout=15,
               message=f"launcher {launcher} did not get focus after HOME")
