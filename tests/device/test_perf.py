"""Performance tests = a performance REGRESSION GATE.

Each test measures a number, stores it in results/perf_history.csv together
with the build fingerprint, and fails if it is worse than the baseline
(median of previous passing runs on the same device model) by more than
--perf-tolerance (default 20%).
"""
import importlib.util
import threading
import time

import pytest

from framework import device as dev
from framework import perf

pytestmark = pytest.mark.perf
SETTINGS_PKG = "com.android.settings"


def open_settings_list(adb, ui):
    adb.shell("am start -W -S -a android.settings.SETTINGS")   # -S: fresh process
    assert ui(scrollable=True).wait(timeout=10), "Settings list not found"


def swipe_list(ui, swipes=10):
    for i in range(swipes):
        ui.swipe_ext("up" if i % 2 == 0 else "down", scale=0.8)


@pytest.mark.ui
def test_settings_scroll_jank(adb, ui, perf_gate, request):
    open_settings_list(adb, ui)
    perf.reset_gfxinfo(adb, SETTINGS_PKG)        # count only frames from now on
    swipe_list(ui, swipes=10)
    stats = perf.read_gfxinfo(adb, SETTINGS_PKG)
    print(f"frames={stats.total_frames} janky={stats.janky_frames} ({stats.janky_percent:.1f}%) "
          f"p90={stats.p90_ms}ms p99={stats.p99_ms}ms")
    assert stats.total_frames > 0, "no frames rendered - did the scroll happen?"
    check = perf_gate("settings_scroll_jank_pct", stats.janky_percent, "%", min_slack=5.0,
                      absolute_max=request.config.getoption("--max-jank-percent"))
    assert check.ok, check.message


def record_in_background(fn):
    """Run fn() in a thread; return (thread, errors). Errors are re-raised by the caller."""
    errors = []

    def run():
        try:
            fn()
        except Exception as exc:   # an exception in a thread would otherwise vanish
            errors.append(exc)

    t = threading.Thread(target=run)
    t.start()
    return t, errors


@pytest.mark.ui
def test_perfetto_jank_during_scroll(adb, ui, build, device_session, perf_gate, request):
    """Record a Perfetto trace while scrolling Settings, then measure jank FROM THE TRACE.

    gfxinfo says HOW MUCH jank; the trace also says WHY (the longest work on
    the main thread). Open the saved trace in https://ui.perfetto.dev too.
    """
    pytest.importorskip("perfetto", reason="pip install perfetto")
    from framework import trace_analysis

    out = device_session.results_dir / "traces" / "settings_scroll.perfetto-trace"
    open_settings_list(adb, ui)
    t, errors = record_in_background(lambda: perf.capture_perfetto(adb, out, duration_s=10, sdk=build.sdk))
    time.sleep(2)          # perfetto needs a moment to start; this is setup, not a test wait
    swipe_list(ui, swipes=10)
    t.join(timeout=150)
    if errors:
        raise errors[0]
    assert out.exists() and out.stat().st_size > 10_000, "trace is missing or suspiciously small"

    stats = trace_analysis.frame_stats(out, SETTINGS_PKG)
    print(stats.to_text())
    print(f"trace saved: {out}  ->  open it at https://ui.perfetto.dev")
    assert stats.total_frames > 0, (f"no frames of {SETTINGS_PKG} found in the trace "
                                    f"(source={stats.source}) - was the scroll captured?")
    check = perf_gate(f"settings_scroll_jank_pct_perfetto_{stats.source}", stats.janky_percent, "%",
                      min_slack=5.0, absolute_max=request.config.getoption("--max-jank-percent"))
    assert check.ok, check.message


@pytest.mark.slow
@pytest.mark.reboot
def test_boot_time(adb, build, request, perf_gate, device_session):
    """Boot time two ways:

    1. wall clock: 'adb reboot' -> sys.boot_completed, median of N reboots (gated)
    2. Perfetto boot trace (Android 13+): one EXTRA traced reboot, not part of
       the median because tracing itself slows boot down a little. Gives the
       boot timeline: system_server / SystemUI / launcher start since kernel start.
    """
    runs = request.config.getoption("--boot-runs")
    result = perf.measure_boot_time(adb, runs=runs)
    print(f"boot samples: {result.samples} -> median {result.median:.1f}s")
    check = perf_gate("boot_time_s", result.median, "s", min_slack=5.0)

    if build.sdk >= 33 and importlib.util.find_spec("perfetto"):
        from framework import trace_analysis
        launcher = dev.home_package(adb)
        if perf.arm_boot_trace(adb, duration_s=60):
            adb.reboot_and_measure()
            trace = perf.collect_boot_trace(adb, device_session.results_dir / "traces" / "boot.perfetto-trace")
            if trace:
                phases = trace_analysis.boot_phases(trace, launcher)
                print(phases.to_text())
                if "launcher_start" in phases.phases:
                    perf_gate("boot_launcher_start_s_perfetto", phases.phases["launcher_start"], "s", min_slack=5.0)
            else:
                print("Perfetto boot trace was not produced on this build")
        else:
            print("this build does not allow Perfetto boot tracing (persist.debug.perfetto.boottrace)")

    dev.wake_and_unlock(adb)   # the reboots re-locked the screen
    assert check.ok, check.message
