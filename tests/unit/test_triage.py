import pytest

from framework import triage
from framework.triage import Layer
from tests.unit.fakes import DATA, data


@pytest.mark.parametrize("log, layer, rule, process", [
    ("app_crash.log", Layer.APP, "app_crash", "com.example.notes"),
    ("anr.log", Layer.APP, "anr", "com.example.gallery"),
    ("system_server_crash.log", Layer.FRAMEWORK, "framework_crash", "system_server"),
    ("hal_tombstone.log", Layer.HAL, "hal_native_crash", "android.hardware.camera.provider@2.4-service_64"),
    ("kernel_panic.log", Layer.KERNEL, "kernel_panic", "kernel"),
    ("selinux.log", Layer.SELINUX, "selinux_denial", "hal_sensors_default"),
])
def test_each_layer_signature(log, layer, rule, process):
    result = triage.triage({log: data(log)})
    assert result.layer == layer
    assert result.primary.rule == rule
    assert result.primary.process == process
    assert result.primary.evidence  # the exact log line is kept as evidence


def test_clean_log_is_unknown():
    result = triage.triage({"clean": data("clean.log")})
    assert result.layer == Layer.UNKNOWN and result.primary is None
    assert "UNKNOWN" in result.summary()


def test_root_cause_wins_over_symptoms():
    # The HAL crash makes the camera app crash afterwards. The app crash is a
    # SYMPTOM; the deeper HAL crash must be reported as the likely root cause.
    result = triage.triage({"log": data("hal_tombstone.log")})
    rules = [f.rule for f in result.findings]
    assert rules[0] == "hal_native_crash" and "app_crash" in rules


def test_same_crash_in_logcat_and_tombstone_is_reported_once():
    result = triage.triage({"log": data("hal_tombstone.log")})
    assert [f.rule for f in result.findings].count("hal_native_crash") == 1


def test_system_server_native_crash_is_framework():
    line = ("F libc    : Fatal signal 6 (SIGABRT), code -1 (SI_QUEUE) in tid 1600 (android.bg), "
            "pid 1532 (system_server)")
    assert triage.triage({"l": line}).layer == Layer.FRAMEWORK


def test_app_native_crash_is_app():
    line = "F libc    : Fatal signal 11 (SIGSEGV), code 1, fault addr 0x0 in tid 4000 (RenderThread), pid 4000 (com.game.app)"
    result = triage.triage({"l": line})
    assert result.layer == Layer.APP and result.primary.rule == "app_native_crash"


def test_kernel_beats_everything():
    combined = data("app_crash.log") + "\n" + data("kernel_panic.log")
    assert triage.triage({"all": combined}).layer == Layer.KERNEL


def test_report_text_lists_findings():
    text = triage.triage({"x": data("hal_tombstone.log")}).to_text()
    assert text.startswith("Likely layer: HAL") and "All findings" in text


def test_cli_on_a_folder(capsys):
    assert triage.main([str(DATA / "anr.log")]) == 0
    assert "Likely layer: APP" in capsys.readouterr().out


def test_tracing_daemon_denials_are_ignored():
    log = ('12-12 00:56:23.637   595   595 W traced_probes: type=1400 audit(0.0:318): avc:  denied  { read } '
           'for  name="current_tracer" dev="tracefs" ino=30 scontext=u:r:traced_probes:s0 '
           'tcontext=u:object_r:debugfs_tracing_debug:s0 tclass=file permissive=0\n')
    assert triage.triage({"logcat": log}).layer == Layer.UNKNOWN
    assert triage.triage({"logcat": data("selinux.log")}).layer == Layer.SELINUX   # real ones still count
