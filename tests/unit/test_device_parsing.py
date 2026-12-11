from framework import device as dev
from framework.adb import Adb
from tests.unit.fakes import FakeRunner, data


def test_parse_getprop():
    props = dev.parse_getprop(data("getprop.txt"))
    assert props["ro.product.model"] == "sdk_gphone64_x86_64"
    assert props["ro.build.version.sdk"] == "34"


def test_build_info_from_device():
    runner = FakeRunner({"shell getprop": data("getprop.txt")})
    info = dev.build_info(Adb("emulator-5554", runner=runner))
    assert info.fingerprint.startswith("google/sdk_gphone64_x86_64/")
    assert info.android_version == "14" and info.sdk == 34
    assert info.security_patch == "2023-09-05"
    assert info.is_emulator is True
    assert "Android 14" in info.short()


def test_real_phone_is_not_emulator():
    props = {"ro.hardware": "qcom", "ro.build.fingerprint": "nxt/aiplus/pulse:14/X/1:user/release-keys",
             "ro.product.model": "Pulse"}
    assert dev.is_emulator_props(props) is False


def test_focused_package_from_window_dump():
    assert dev.parse_focused_package(data("dumpsys_window.txt")) == "com.google.android.apps.nexuslauncher"


def test_focused_package_falls_back_to_resumed_activity():
    activities = "  topResumedActivity=ActivityRecord{abc u0 com.android.settings/.Settings t9}"
    assert dev.parse_focused_package("mCurrentFocus=null", activities) == "com.android.settings"


def test_resolve_home_activity():
    out = ("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true\n"
           "com.android.launcher3/.uioverrides.QuickstepLauncher\n")
    assert dev.parse_resolve_activity(out) == "com.android.launcher3"


def test_prepare_disables_animations_and_restore_puts_them_back():
    runner = FakeRunner(default="1.0")
    adb = Adb("x", runner=runner)
    original = dev.prepare(adb)
    assert "shell settings put global window_animation_scale 0" in runner.calls
    assert original["animator_duration_scale"] == "1.0"
    dev.restore(adb, original)
    assert "shell settings put global window_animation_scale 1.0" in runner.calls


def test_has_feature():
    runner = FakeRunner({"shell pm list features": "feature:android.hardware.wifi\nfeature:android.hardware.bluetooth\n"})
    adb = Adb("x", runner=runner)
    assert dev.has_feature(adb, "android.hardware.bluetooth")
    assert not dev.has_feature(adb, "android.hardware.nfc")
