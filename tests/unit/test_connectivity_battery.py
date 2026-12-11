from framework import battery
from framework import connectivity as net
from framework.adb import Adb, CommandResult
from tests.unit.fakes import FakeRunner, data


def test_wifi_state_from_cmd_wifi_status_and_dumpsys():
    assert net.parse_wifi_state("Wifi is enabled\nWifi scanning is always available") is True
    assert net.parse_wifi_state("Wi-Fi is disabled\nStay-awake conditions: 0") is False
    assert net.parse_wifi_state("Unknown command: status") is None


def test_wifi_enabled_falls_back_to_dumpsys_on_old_builds():
    runner = FakeRunner({"shell cmd wifi status": CommandResult("Unknown command", "", 255),
                         "shell dumpsys wifi": "Wi-Fi is enabled\n"})
    assert net.wifi_enabled(Adb("x", runner=runner)) is True


def test_bluetooth_state_parsing():
    assert net.parse_bluetooth_state("Bluetooth Status\n  enabled: true\n  state: ON\n") is True
    assert net.parse_bluetooth_state("Bluetooth Status\n  state: OFF\n") is False
    assert net.parse_bluetooth_state("nothing here") is None


def test_set_bluetooth_falls_back_to_svc():
    runner = FakeRunner({"shell cmd bluetooth_manager enable": CommandResult("", "no service", 255)})
    net.set_bluetooth(Adb("x", runner=runner), True)
    assert runner.calls[-1] == "shell svc bluetooth enable"


def test_parse_dumpsys_battery():
    state = battery.parse_dumpsys_battery(data("dumpsys_battery.txt"))
    assert state["level"] == "87" and state["status"] == "2"
    assert state["AC powered"] == "true" and state["temperature"] == "250"
    assert battery.STATUS_NAMES[int(state["status"])] == "charging"
