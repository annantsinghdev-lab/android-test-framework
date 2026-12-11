"""pytest plugin: command-line options, run history, triage + perf summaries.

pytest calls functions named ``pytest_*`` ("hooks") at fixed moments of a
run. This file uses those hooks to:

* add our options (--serial, --results-dir, --run-slow ...)
* remember each test's result so fixtures can see "did the test fail?"
* write results/history.json at the end (for the flaky report)
* move tests that reboot the device to the very end of the run
* print a "failure triage" and a "performance" section after the run
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from framework.report import RunRecorder

RECORDER = pytest.StashKey[RunRecorder]()
TRIAGE = pytest.StashKey[list]()      # [(nodeid, TriageResult, folder)]
PERF = pytest.StashKey[list]()        # [CheckResult]
DEVICE_LINE = pytest.StashKey[str]()


def pytest_addoption(parser):
    g = parser.getgroup("android", "Android device testing")
    g.addoption("--serial", default=os.environ.get("ANDROID_SERIAL"),
                help="device serial to test (default: $ANDROID_SERIAL or the only connected device)")
    g.addoption("--results-dir", default="results", help="where logs, history and perf data go")
    g.addoption("--require-device", action="store_true",
                help="ERROR instead of SKIP when no device is connected (use in CI)")
    g.addoption("--run-slow", action="store_true", help="also run slow tests (boot time: reboots 3x)")
    g.addoption("--run-demo-failures", action="store_true",
                help="run the deliberately failing demo tests (to show logs + triage)")
    g.addoption("--no-crash-check", action="store_true",
                help="do not fail tests whose logcat contains FATAL EXCEPTION / ANR")
    g.addoption("--crash-ignore", default="",
                help="comma-separated packages whose crashes the crash check ignores")
    g.addoption("--boot-runs", type=int, default=3, help="reboots for the boot-time test")
    g.addoption("--perf-tolerance", type=float, default=0.20,
                help="allowed slowdown vs baseline, 0.20 = 20%%")
    g.addoption("--perf-warmup", type=int, default=3,
                help="samples to collect before a metric is gated (default 3)")
    g.addoption("--max-jank-percent", type=float, default=None,
                help="optional hard ceiling for janky-frame %% (default: baseline gate only)")


def pytest_configure(config):
    results = Path(config.getoption("--results-dir"))
    config.stash[RECORDER] = RunRecorder(history_path=results / "history.json")
    config.stash[TRIAGE] = []
    config.stash[PERF] = []
    config.addinivalue_line("markers", "device: needs a connected Android device/emulator")


def pytest_collection_modifyitems(config, items):
    skip_slow = pytest.mark.skip(reason="slow test: run with --run-slow")
    skip_demo = pytest.mark.skip(reason="demo failure: run with --run-demo-failures")
    for item in items:
        if "slow" in item.keywords and not config.getoption("--run-slow"):
            item.add_marker(skip_slow)
        if "demo" in item.keywords and not config.getoption("--run-demo-failures"):
            item.add_marker(skip_demo)
    # Rebooting kills the UI Automator session and resets state, so tests that
    # reboot run LAST. sort() is stable: everything else keeps its order.
    items.sort(key=lambda it: 1 if "reboot" in it.keywords else 0)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Attach each phase's report to the test item: item.rep_setup / rep_call / rep_teardown.

    Fixtures read ``request.node.rep_call.failed`` in their teardown to decide
    whether to collect failure evidence.
    """
    outcome = yield
    rep = outcome.get_result()
    setattr(item, "rep_" + rep.when, rep)


_CONFIG = None  # this hook gets no `config` argument, so keep a reference


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    global _CONFIG
    _CONFIG = session.config


def pytest_runtest_logreport(report):
    """Called for every phase (setup/call/teardown) of every attempt, including reruns."""
    if _CONFIG is not None:
        _CONFIG.stash[RECORDER].record(report.nodeid, report.when, report.outcome,
                                       getattr(report, "duration", 0.0))


def pytest_sessionfinish(session, exitstatus):
    rec = session.config.stash.get(RECORDER, None)
    if rec is not None and rec.tests and not hasattr(session.config, "workerinput"):
        rec.save()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    tr = terminalreporter
    if config.stash.get(DEVICE_LINE, None):
        tr.write_sep("=", "device under test")
        tr.write_line(config.stash[DEVICE_LINE])
    perf = config.stash.get(PERF, [])
    if perf:
        tr.write_sep("=", "performance")
        for check in perf:
            tr.write_line(check.message)
    triaged = config.stash.get(TRIAGE, [])
    if triaged:
        tr.write_sep("=", "failure triage (first guess - verify in the saved logs)")
        for nodeid, result, folder in triaged:
            tr.write_line(f"{nodeid}")
            tr.write_line(f"    layer   : {result.layer.value.upper()}")
            tr.write_line(f"    evidence: {result.summary()}")
            tr.write_line(f"    logs    : {folder}")
    rec = config.stash.get(RECORDER, None)
    if rec is not None and rec.tests:
        tr.write_line(f"run history -> {rec.history_path}  (flaky report: python -m framework.report)")


def safe_name(nodeid: str) -> str:
    """'tests/device/test_x.py::test_y[param]' -> 'test_x.py__test_y_param_' (file-system safe)."""
    name = nodeid.split("/")[-1].replace("::", "__")
    return re.sub(r"[^\w.-]+", "_", name)[:150]
