"""dumpsys dropbox triage and CTS per-failure triage."""
import gzip

from framework import cts, triage
from framework.cts import CtsFailure
from framework.triage import Layer
from tests.unit.fakes import DATA, data


def test_parse_dropbox_entries():
    entries = triage.parse_dropbox(data("dumpsys_dropbox.txt"))
    assert [e.tag for e in entries] == ["data_app_crash", "data_app_crash",
                                        "SYSTEM_TOMBSTONE_PROTO_WITH_HEADERS", "system_server_watchdog"]
    assert entries[1].time == "2026-12-11 10:15:02"
    assert "counter overflow" in entries[1].body


def test_entries_since_drops_older_crashes():
    entries = triage.entries_since(triage.parse_dropbox(data("dumpsys_dropbox.txt")), "2026-12-11 10:00:00")
    assert len(entries) == 3
    assert all("com.example.old" not in e.body for e in entries)


def test_dropbox_triage_finds_each_layer():
    findings = triage.triage_dropbox(data("dumpsys_dropbox.txt"))
    got = {(f.layer, f.rule, f.process) for f in findings}
    assert (Layer.APP, "app_crash", "com.annant.counter") in got
    # binary tombstone: the HAL binary path is recovered from the readable strings
    assert (Layer.HAL, "hal_native_crash", "android.hardware.audio.service.ranchu") in got
    assert (Layer.FRAMEWORK, "watchdog", "system_server") in got


def test_dropbox_source_is_routed_and_hal_wins():
    result = triage.triage({"results/x/dropbox.txt": data("dumpsys_dropbox.txt")})
    assert result.layer == Layer.HAL            # HAL crash outranks watchdog and app crash


def test_triage_reads_gzipped_logs(tmp_path):
    with gzip.open(tmp_path / "device_logcat.txt.gz", "wt") as fh:
        fh.write(data("kernel_panic.log"))
    assert triage.triage_paths([tmp_path]).layer == Layer.KERNEL


def _fail(message, stack="", module="CtsFooTestCases"):
    return CtsFailure(module=module, abi="x86_64", test="a.B#c", message=message, stack=stack)


def test_cts_plain_assertion_is_unknown():
    res = cts.parse_result_xml(DATA / "cts_test_result.xml")
    [t] = cts.triage_result(res)
    assert t.layer == Layer.UNKNOWN and "assertion" in t.reason


def test_cts_hal_error():
    t = cts.classify_failure(_fail("android.os.ServiceSpecificException: Status(-8, EX_SERVICE_SPECIFIC)"))
    assert t.layer == Layer.HAL


def test_cts_system_server_died():
    t = cts.classify_failure(_fail("android.os.DeadSystemException"))
    assert t.layer == Layer.FRAMEWORK


def test_cts_exception_inside_framework_code():
    stack = ("java.lang.NullPointerException\n"
             "\tat android.app.ActivityThread.performLaunchActivity(ActivityThread.java:3800)\n"
             "\tat android.view.cts.ViewTest.testDraw(ViewTest.java:12)\n"
             "\tat org.junit.runners.ParentRunner.run(ParentRunner.java:1)")
    t = cts.classify_failure(_fail("java.lang.NullPointerException", stack))
    assert t.layer == Layer.FRAMEWORK and "ActivityThread" in t.reason


def test_cts_selinux_and_kernel_modules():
    assert cts.classify_failure(_fail("x", module="CtsSecurityHostTestCases SELinux")).layer == Layer.SELINUX
    assert cts.classify_failure(_fail("CONFIG_SECCOMP_FILTER not set")).layer == Layer.KERNEL


def test_cts_crash_uses_device_logs(tmp_path):
    (tmp_path / "logcat-on-failure.txt").write_text(data("hal_tombstone.log"))
    res = cts.CtsResult("fp", 0, 1, 1, 1, failures=[_fail("Instrumentation run failed due to 'Process crashed.'")])
    [t] = cts.triage_result(res, tmp_path)
    assert t.layer == Layer.HAL and "device logs" in t.reason


def test_cts_logs_dir_layout(tmp_path):
    xml = tmp_path / "android-cts" / "results" / "2026.12.11_10.00.00" / "test_result.xml"
    xml.parent.mkdir(parents=True)
    xml.write_text(data("cts_test_result.xml"))
    logs = tmp_path / "android-cts" / "logs" / "2026.12.11_10.00.00"
    logs.mkdir(parents=True)
    assert cts.find_logs_dir(xml) == logs


def test_cts_triage_cli(capsys):
    rc = cts.main(["triage", str(DATA / "cts_test_result.xml")])
    out = capsys.readouterr().out
    assert rc == 1 and "Failure triage by layer: UNKNOWN=1" in out


def test_tradefed_command_extra_args():
    cmd = cts.tradefed_command("/cts", "CtsGestureTestCases", "emulator-5554", None, ["--skip-preconditions"])
    assert cmd[1:] == ["run", "commandAndExit", "cts", "-m", "CtsGestureTestCases",
                       "-s", "emulator-5554", "--skip-preconditions"]


def test_latest_result_finds_nested_and_newest(tmp_path):
    import os
    old = tmp_path / "results" / "2026.12.12_02.26" / "test_result.xml"
    new = tmp_path / "results" / "2026.12.12_02.37" / "inv_1" / "test_result.xml"   # CTS 15: one level deeper
    for f, t in ((old, 1000), (new, 2000)):
        f.parent.mkdir(parents=True)
        f.write_text(data("cts_test_result.xml"))
        os.utime(f, (t, t))
    assert cts.latest_result(tmp_path) == new
    assert cts._resolve_xml(tmp_path) == new


def test_run_module_detects_the_new_result(tmp_path, monkeypatch):
    import os
    xml = tmp_path / "results" / "a" / "test_result.xml"
    xml.parent.mkdir(parents=True)
    xml.write_text(data("cts_test_result.xml"))
    os.utime(xml, (1000, 1000))

    def fake_tradefed(cmd, **kw):            # tradefed writes a newer, nested result
        out = tmp_path / "results" / "b" / "x" / "test_result.xml"
        out.parent.mkdir(parents=True)
        out.write_text(data("cts_test_result.xml"))

    monkeypatch.setattr(cts.subprocess, "run", fake_tradefed)
    result, path = cts.run_module(tmp_path, "CtsGestureTestCases")
    assert path.parts[-3:] == ("b", "x", "test_result.xml") and result.failed == 1
