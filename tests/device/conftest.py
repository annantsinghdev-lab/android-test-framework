"""Fixtures for tests that run against a real device or emulator.

Fixture = a function pytest runs automatically before (and after, via
``yield``) a test. Scope "session" = once for the whole run; default scope
= once per test.

    device_session (session)  find the device, wait for boot, read build info,
                              disable animations, unlock - restore at the end
    device_logs  (every test) clear logcat before; after: save logcat, and on
                              failure collect evidence + run triage; fail the
                              test if an app crashed / ANR'd during it
    adb / build / ui / perf_gate   handy shortcuts used by the tests
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from framework import device as dev
from framework import triage
from framework.adb import Adb, AdbError, AdbNotFound, list_devices
from framework.perf import PerfStore
from framework.pytest_plugin import DEVICE_LINE, PERF, RECORDER, TRIAGE, safe_name

CRASH_RULES = {"app_crash", "anr", "framework_crash", "watchdog"}


@dataclass
class DeviceSession:
    adb: Adb
    info: dev.BuildInfo
    results_dir: Path
    original_settings: dict


def _resolve_serial(config) -> tuple[str | None, str]:
    """Pick the device to test. Returns (serial, reason-if-none)."""
    wanted = config.getoption("--serial")
    try:
        devices = list_devices()
    except AdbNotFound as exc:
        return None, str(exc)
    except AdbError as exc:
        return None, f"'adb devices' failed: {exc}"
    ready = [d.serial for d in devices if d.ready]
    not_ready = [f"{d.serial} ({d.state})" for d in devices if not d.ready]
    if wanted:
        if wanted in ready:
            return wanted, ""
        return None, f"device '{wanted}' is not connected/ready. Ready: {ready or 'none'}"
    if len(ready) == 1:
        return ready[0], ""
    if not ready:
        hint = f" Not ready: {', '.join(not_ready)}." if not_ready else ""
        return None, ("No Android device/emulator found in 'adb devices'." + hint +
                      " Start an emulator (or plug in a phone with USB debugging on).")
    return None, (f"{len(ready)} devices connected ({', '.join(ready)}). Pick one with --serial, "
                  "or run all of them with: python -m framework all-devices")


@pytest.fixture(scope="session")
def device_session(request, record_testsuite_property):
    config = request.config
    serial, why = _resolve_serial(config)
    if not serial:
        if config.getoption("--require-device"):
            pytest.fail(why, pytrace=False)
        pytest.skip(why)

    adb = Adb(serial)
    adb.wait_for_boot(timeout=240)
    info = dev.build_info(adb)
    original = dev.prepare(adb)

    results = Path(config.getoption("--results-dir"))
    results.mkdir(parents=True, exist_ok=True)
    (results / "build_info.json").write_text(json.dumps(info.as_dict(), indent=2), encoding="utf-8")

    # Every report carries the build under test.
    rec = config.stash[RECORDER]
    rec.build, rec.serial, rec.model = info.fingerprint, serial, info.model
    config.stash[DEVICE_LINE] = f"{serial}: {info.short()}\nfingerprint: {info.fingerprint}"
    for key in ("fingerprint", "model", "android_version", "security_patch", "serial"):
        record_testsuite_property(key, str(getattr(info, key)))

    yield DeviceSession(adb, info, results, original)

    dev.restore(adb, original)


@pytest.fixture
def adb(device_session) -> Adb:
    return device_session.adb


@pytest.fixture
def build(device_session) -> dev.BuildInfo:
    return device_session.info


@pytest.fixture(scope="session")
def ui(device_session):
    """uiautomator2 device: the Python client for Android's UI Automator."""
    u2 = pytest.importorskip("uiautomator2", reason="pip install uiautomator2")
    d = u2.connect(device_session.adb.serial)
    return d


@pytest.fixture
def perf_gate(request, device_session):
    """Record a metric in results/perf_history.csv and compare it to the baseline."""
    info = device_session.info
    store = PerfStore(device_session.results_dir / "perf_history.csv", info.fingerprint, info.model, info.serial,
                      min_samples=request.config.getoption("--perf-warmup"))
    tolerance = request.config.getoption("--perf-tolerance")

    def gate(metric: str, value: float, unit: str = "", min_slack: float = 0.0, absolute_max=None):
        check = store.record_and_check(metric, value, unit, tolerance=tolerance,
                                       min_slack=min_slack, absolute_max=absolute_max)
        request.config.stash[PERF].append(check)
        return check

    return gate


# --------------------------------------------------------------------------- #
# Per-test log capture, failure evidence, triage and crash check
# --------------------------------------------------------------------------- #
def _try(fn, *args, **kwargs) -> str:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # evidence collection must never crash the run
        return f"<could not collect: {exc}>"


def collect_failure_evidence(adb: Adb, folder: Path, logcat: str, start_epoch: int,
                             start_time: str = "") -> dict[str, str]:
    """A 'bugreport-lite': the few files a human looks at first."""
    folder.mkdir(parents=True, exist_ok=True)
    texts = {"logcat": logcat}
    texts["dumpsys_activity"] = _try(adb.shell, "dumpsys activity", timeout=90, check=False)
    texts["dmesg"] = _try(adb.shell, "dmesg | tail -n 400", check=False) or "<empty: dmesg needs root>"

    # Tombstones = native crash reports. Only keep ones written DURING this
    # test, otherwise an old unrelated crash would mislead the triage.
    listing = _try(adb.shell, "stat -c '%Y %n' /data/tombstones/tombstone_* 2>/dev/null", check=False)
    texts["tombstones"] = listing or "<none, or /data/tombstones not readable (needs root)>"
    fresh = []
    for line in listing.splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) >= start_epoch:
            fresh.append(parts[1])
    for path in fresh[-2:]:
        texts["tombstone_" + Path(path).name] = _try(adb.shell, f"head -n 300 {path}", check=False)

    # dumpsys dropbox: Android's crash archive (crashes, ANRs, watchdogs, tombstones).
    # Readable WITHOUT root, so it also works on locked 'user' builds. Filter to
    # today's entries on the device, then keep only those written during this test.
    if start_time:
        raw = _try(adb.shell, f"dumpsys dropbox --print {start_time.split()[0]}", timeout=60, check=False)
        entries = triage.entries_since(triage.parse_dropbox(raw), start_time)
        texts["dropbox"] = "\n".join(e.header + "\n" + e.body for e in entries) or "<no dropbox entries during this test>"

    for name, text in texts.items():
        (folder / f"{name}.txt").write_text(text, encoding="utf-8", errors="replace")
    _try(adb.screenshot, folder / "screenshot.png")
    return texts


@pytest.fixture(autouse=True)
def device_logs(request, device_session):
    adb = device_session.adb
    config = request.config
    try:
        start_epoch = int(adb.shell("date +%s", check=False) or 0)
    except ValueError:
        start_epoch = 0
    start_time = adb.shell("date '+%Y-%m-%d %H:%M:%S'", check=False).strip()   # for dropbox
    adb.logcat_clear()

    yield  # ---------------- the test runs here ----------------

    node = request.node
    name = safe_name(node.nodeid)
    attempt = getattr(node, "execution_count", 1)  # set by pytest-rerunfailures
    if attempt > 1:
        name += f"__attempt{attempt}"
    logs_dir = device_session.results_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    logcat = adb.logcat_dump()
    (logs_dir / f"{name}.log").write_text(logcat, encoding="utf-8", errors="replace")

    failed = any(getattr(node, f"rep_{w}", None) is not None and getattr(node, f"rep_{w}").failed
                 for w in ("setup", "call"))
    if failed:
        folder = device_session.results_dir / "failures" / name
        texts = collect_failure_evidence(adb, folder, logcat, start_epoch, start_time)
        result = triage.triage({k: v for k, v in texts.items() if k != "dumpsys_activity"})
        (folder / "triage.txt").write_text(result.to_text(), encoding="utf-8")
        config.stash[TRIAGE].append((node.nodeid, result, folder))
        return

    if config.getoption("--no-crash-check"):
        return
    ignore = {p.strip() for p in config.getoption("--crash-ignore").split(",") if p.strip()}
    crashes = [f for f in triage.triage_text(logcat, "logcat")
               if f.rule in CRASH_RULES and (f.process or "").split(":")[0] not in ignore]
    if crashes:
        folder = device_session.results_dir / "failures" / name
        texts = collect_failure_evidence(adb, folder, logcat, start_epoch, start_time)
        result = triage.triage({k: v for k, v in texts.items() if k != "dumpsys_activity"})
        (folder / "triage.txt").write_text(result.to_text(), encoding="utf-8")
        config.stash[TRIAGE].append((node.nodeid, result, folder))
        pytest.fail(f"crash during test (test body passed): {crashes[0].describe()}  "
                    f"-> evidence in {folder}", pytrace=False)
