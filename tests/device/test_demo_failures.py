"""Deliberately FAILING tests that show the evidence + triage pipeline.

They are skipped unless you pass --run-demo-failures:

    pytest tests/device/test_demo_failures.py --run-demo-failures -v

After the run, look at the "failure triage" section of the output and at
results/failures/<test>/ (logcat, dumpsys, tombstones, screenshot, triage.txt).
"""
import pytest

from framework import device as dev
from framework.waits import wait_until

pytestmark = pytest.mark.demo
SETTINGS_PKG = "com.android.settings"


def test_demo_app_crash_is_triaged_as_app(adb):
    """`am crash <pkg>` makes the app throw -> 'FATAL EXCEPTION' -> triage says APP."""
    adb.shell("am start -W -a android.settings.SETTINGS")
    adb.shell(f"am crash {SETTINGS_PKG}", check=False)
    # This assertion fails on purpose: Settings just crashed, so it is not in front.
    wait_until(lambda: dev.focused_package(adb) == SETTINGS_PKG, timeout=3,
               message="Settings is not in the foreground (it crashed)")
    assert False, "demo: Settings crashed - see the triage section"


def test_demo_hal_crash_is_triaged_as_hal(adb, build):
    """Kill a harmless HAL process with SIGSEGV (needs root -> emulator 'google_apis' images).

    init restarts the HAL automatically. A tombstone is written -> triage says HAL.
    """
    out = adb.run("root", check=False, timeout=30)   # restarts adbd as root if the build allows it
    if "cannot run as root" in out:
        pytest.skip("adb root not available (use a google_apis emulator image, not google_play)")
    adb.run("wait-for-device", timeout=60)
    ps = adb.shell("ps -A -o PID,NAME", check=False)
    candidates = [line.split() for line in ps.splitlines()
                  if any(h in line for h in ("android.hardware.vibrator", "android.hardware.lights",
                                             "android.hardware.light"))]
    if not candidates:
        pytest.skip("no vibrator/lights HAL process found to crash safely")
    pid, name = candidates[0][0], candidates[0][-1]
    adb.shell(f"kill -SEGV {pid}", check=False)
    assert False, f"demo: crashed HAL {name} (pid {pid}) - see the triage section"


def test_demo_plain_assertion_is_unknown(adb):
    """A failure with no crash in the logs -> triage says UNKNOWN (test/timing problem)."""
    assert adb.getprop("ro.product.model") == "this-is-not-the-model", "demo: plain assertion failure"
