import pytest

from framework.adb import Adb, AdbError, AdbTimeout, CommandResult, list_devices, parse_devices
from tests.unit.fakes import FakeRunner


def test_serial_is_passed_with_dash_s():
    seen = []

    def runner(cmd, timeout, binary=False):
        seen.append(cmd)
        return CommandResult("ok\n", "", 0)

    out = Adb("emulator-5554", runner=runner, adb_path="adb").shell("echo ok")
    assert out == "ok"                                  # stdout is stripped
    assert seen[0] == ["adb", "-s", "emulator-5554", "shell", "echo ok"]


def test_nonzero_exit_raises_clear_error():
    runner = FakeRunner({"shell false": CommandResult("", "boom", 1)})
    with pytest.raises(AdbError) as exc:
        Adb("x", runner=runner).shell("false")
    assert "exit 1" in str(exc.value) and "boom" in str(exc.value)


def test_check_false_returns_output_instead_of_raising():
    runner = FakeRunner({"shell false": CommandResult("partial", "boom", 1)})
    assert Adb("x", runner=runner).shell("false", check=False) == "partial"


def test_timeout_propagates():
    runner = FakeRunner({"shell sleep 99": AdbTimeout(["adb", "shell", "sleep 99"], 1)})
    with pytest.raises(AdbTimeout):
        Adb("x", runner=runner).shell("sleep 99", timeout=1)


def test_parse_devices_states_and_details():
    out = ("List of devices attached\n"
           "* daemon started successfully\n"
           "emulator-5554          device product:sdk_gphone64 model:sdk_gphone64 transport_id:1\n"
           "R58M12345AB            unauthorized usb:1-1 transport_id:2\n\n")
    devs = parse_devices(out)
    assert [(d.serial, d.state, d.ready) for d in devs] == [
        ("emulator-5554", "device", True), ("R58M12345AB", "unauthorized", False)]
    assert devs[0].details["model"] == "sdk_gphone64"


def test_list_devices_uses_runner():
    runner = FakeRunner({"devices -l": "List of devices attached\nemulator-5556\tdevice\n"})
    assert [d.serial for d in list_devices(runner=runner, adb_path="adb")] == ["emulator-5556"]


def test_is_booted_never_raises_when_device_offline():
    runner = FakeRunner({"shell getprop sys.boot_completed": AdbError(["adb"], 1, "", "device offline")})
    assert Adb("x", runner=runner).is_booted() is False


def test_wait_for_boot_polls_until_property_is_1():
    answers = iter(["", "", "1"])
    runner = FakeRunner({"wait-for-device": "", "shell getprop sys.boot_completed": lambda: next(answers)})
    waited = Adb("x", runner=runner).wait_for_boot(timeout=5, interval=0.01)
    assert waited >= 0
    assert runner.calls.count("shell getprop sys.boot_completed") == 3


def test_wait_for_boot_times_out():
    runner = FakeRunner({"wait-for-device": "", "shell getprop sys.boot_completed": "0"})
    with pytest.raises(TimeoutError, match="boot_completed"):
        Adb("x", runner=runner).wait_for_boot(timeout=0.2, interval=0.01)


def test_reboot_waits_for_device_to_go_down_first():
    # After 'adb reboot' the device still says booted=1 twice, then goes down, then boots.
    states = iter(["1", "1", AdbError(["adb"], 1, "", "offline"), "0", "1"])

    def boot_prop():
        v = next(states)
        if isinstance(v, Exception):
            raise v
        return v

    runner = FakeRunner({"reboot": "", "wait-for-device": "", "shell getprop sys.boot_completed": boot_prop})
    Adb("x", runner=runner).reboot_and_measure(timeout=10)
    # all 5 states were consumed: we did NOT stop at the stale "1" right after reboot
    assert runner.calls.count("shell getprop sys.boot_completed") == 5


def test_logcat_clear_failure_is_tolerated():
    runner = FakeRunner({"logcat -c": CommandResult("", "failed to clear the 'main' log", 1)})
    assert Adb("x", runner=runner).logcat_clear() is False
