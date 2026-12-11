"""Performance measurement: boot time, UI jank, Perfetto traces, and a
baseline store that turns numbers into a pass/fail REGRESSION GATE.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from framework.adb import Adb, AdbError


# --------------------------------------------------------------------------- #
# Boot time
# --------------------------------------------------------------------------- #
@dataclass
class BootResult:
    samples: list[float]

    @property
    def median(self) -> float:
        # Median, not mean: one unusually slow boot (a background update,
        # a disk hiccup) would drag the mean up; the median ignores it.
        return statistics.median(self.samples)


def measure_boot_time(adb: Adb, runs: int = 3, timeout: float = 300) -> BootResult:
    """Reboot ``runs`` times; each sample = seconds from 'adb reboot' to boot completed."""
    return BootResult([round(adb.reboot_and_measure(timeout=timeout), 2) for _ in range(runs)])


# --------------------------------------------------------------------------- #
# Jank (dumpsys gfxinfo)
# --------------------------------------------------------------------------- #
@dataclass
class GfxStats:
    total_frames: int
    janky_frames: int
    janky_percent: float
    p50_ms: Optional[int] = None
    p90_ms: Optional[int] = None
    p95_ms: Optional[int] = None
    p99_ms: Optional[int] = None


_TOTAL_RE = re.compile(r"^\s*Total frames rendered:\s*(\d+)", re.MULTILINE)
# Anchored with ':' right after "Janky frames" so the newer
# "Janky frames (legacy): ..." line is NOT matched.
_JANKY_RE = re.compile(r"^\s*Janky frames:\s*(\d+)\s*\(([\d.]+)%\)", re.MULTILINE)
_PCT_RE = re.compile(r"^\s*(50|90|95|99)th percentile:\s*(\d+)ms", re.MULTILINE)


def parse_gfxinfo(text: str) -> GfxStats:
    total = _TOTAL_RE.search(text)
    janky = _JANKY_RE.search(text)
    if not total or not janky:
        raise ValueError("could not find 'Total frames rendered' / 'Janky frames' in gfxinfo output")
    pct = {k: int(v) for k, v in _PCT_RE.findall(text)}
    return GfxStats(
        total_frames=int(total.group(1)),
        janky_frames=int(janky.group(1)),
        janky_percent=float(janky.group(2)),
        p50_ms=pct.get("50"), p90_ms=pct.get("90"), p95_ms=pct.get("95"), p99_ms=pct.get("99"),
    )


def reset_gfxinfo(adb: Adb, package: str) -> None:
    adb.shell(f"dumpsys gfxinfo {package} reset")


def read_gfxinfo(adb: Adb, package: str) -> GfxStats:
    return parse_gfxinfo(adb.shell(f"dumpsys gfxinfo {package}"))


# --------------------------------------------------------------------------- #
# Perfetto system trace
# --------------------------------------------------------------------------- #
PERFETTO_DIR = "/data/misc/perfetto-traces"
PERFETTO_REMOTE = f"{PERFETTO_DIR}/atf_trace.perfetto-trace"
CONFIG_REMOTE = "/data/local/tmp/atf_trace_config.pbtxt"
BOOT_CONFIG_REMOTE = "/data/misc/perfetto-configs/boottrace.pbtxt"
BOOT_TRACE_REMOTE = f"{PERFETTO_DIR}/boottrace.perfetto-trace"


def trace_config(duration_ms: int, atrace_apps: tuple = ("*",), buffer_mb: int = 64) -> str:
    """Perfetto trace config (text proto). Data sources:

    linux.ftrace   - kernel scheduling (who ran on which CPU), CPU frequency,
                     process start/rename, plus atrace markers from the
                     framework and apps (gfx/view = per-frame work, am/wm =
                     activity & window manager, binder = cross-process calls)
    linux.process_stats - full process names (cmdline) for every process
    android.surfaceflinger.frametimeline - expected vs actual time of EVERY
                     frame + jank classification (Android 12+) -> our jank metric
    android.log    - logcat, including the events buffer (boot_progress_*)
    """
    events = ["sched/sched_switch", "sched/sched_waking", "sched/sched_process_exit",
              "sched/sched_process_free", "task/task_newtask", "task/task_rename",
              "power/cpu_frequency", "power/cpu_idle", "power/suspend_resume", "ftrace/print"]
    cats = ["gfx", "view", "input", "am", "wm", "dalvik", "binder_driver", "ss"]
    ftrace = "\n".join(f'      ftrace_events: "{e}"' for e in events)
    ftrace += "\n" + "\n".join(f'      atrace_categories: "{c}"' for c in cats)
    ftrace += "\n" + "\n".join(f'      atrace_apps: "{a}"' for a in atrace_apps)
    return f"""buffers {{
  size_kb: {buffer_mb * 1024}
  fill_policy: DISCARD
}}
buffers {{
  size_kb: 4096
  fill_policy: DISCARD
}}
data_sources {{
  config {{
    name: "linux.ftrace"
    target_buffer: 0
    ftrace_config {{
{ftrace}
      buffer_size_kb: 8192
    }}
  }}
}}
data_sources {{
  config {{
    name: "linux.process_stats"
    target_buffer: 1
    process_stats_config {{
      scan_all_processes_on_start: true
    }}
  }}
}}
data_sources {{
  config {{
    name: "android.surfaceflinger.frametimeline"
    target_buffer: 0
  }}
}}
data_sources {{
  config {{
    name: "android.log"
    target_buffer: 1
    android_log_config {{
      log_ids: LID_DEFAULT
      log_ids: LID_SYSTEM
      log_ids: LID_CRASH
      log_ids: LID_EVENTS
    }}
  }}
}}
duration_ms: {duration_ms}
"""


def _push_text(adb: Adb, text: str, remote: str) -> None:
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".pbtxt", delete=False, encoding="utf-8") as fh:
        fh.write(text)
        local = fh.name
    try:
        adb.push(local, remote)
    finally:
        Path(local).unlink(missing_ok=True)


def capture_perfetto(adb: Adb, local_path: Path, duration_s: int = 10, sdk: int = 0,
                     config: Optional[str] = None) -> Path:
    """Record a system trace on the device and pull it to ``local_path``.

    The config is pushed to /data/local/tmp and piped into perfetto through
    the DEVICE shell (``cat cfg | perfetto -c -``): on Android 11 and older,
    SELinux stops perfetto from opening config files there directly.
    Open the result at https://ui.perfetto.dev, or analyse it with
    framework.trace_analysis.
    """
    if sdk and sdk < 30:
        # Android 9/10 need the tracing daemons switched on explicitly.
        adb.shell("setprop persist.traced.enable 1", check=False)
    _push_text(adb, config or trace_config(duration_s * 1000), CONFIG_REMOTE)
    adb.shell(f"rm -f {PERFETTO_REMOTE}", check=False)
    adb.shell(f"cat {CONFIG_REMOTE} | perfetto --txt -c - -o {PERFETTO_REMOTE}", timeout=duration_s + 90)
    local_path = Path(local_path)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    adb.pull(PERFETTO_REMOTE, str(local_path))
    adb.shell(f"rm -f {PERFETTO_REMOTE} {CONFIG_REMOTE}", check=False)
    if not local_path.exists() or local_path.stat().st_size == 0:
        raise AdbError(["perfetto"], 1, "", "trace file is empty")
    return local_path


def arm_boot_trace(adb: Adb, duration_s: int = 60) -> bool:
    """Ask Android (13+) to start a Perfetto trace automatically on the NEXT boot.

    init starts perfetto with this config as soon as /data is mounted, so the
    trace covers zygote, system_server, SystemUI and the launcher starting.
    Returns False if this build does not allow it.
    """
    try:
        _push_text(adb, trace_config(duration_s * 1000, buffer_mb=128), BOOT_CONFIG_REMOTE)
        adb.shell(f"rm -f {BOOT_TRACE_REMOTE}", check=False)
        adb.shell("setprop persist.debug.perfetto.boottrace 1")
        return adb.shell("getprop persist.debug.perfetto.boottrace", check=False).strip() == "1"
    except AdbError:
        return False


def collect_boot_trace(adb: Adb, local_path: Path, duration_s: int = 60) -> Optional[Path]:
    """After the reboot: wait for the boot trace to finish, then pull it."""
    from framework.waits import wait_until

    def finished() -> bool:
        exists = adb.shell(f"ls {BOOT_TRACE_REMOTE}", check=False).strip() == BOOT_TRACE_REMOTE
        running = adb.shell("pidof perfetto", check=False).strip()
        return exists and not running

    try:
        wait_until(finished, timeout=duration_s + 120, interval=2, message="boot trace did not finish")
        local_path = Path(local_path)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        adb.pull(BOOT_TRACE_REMOTE, str(local_path))
        return local_path if local_path.stat().st_size > 0 else None
    except (TimeoutError, AdbError):
        return None
    finally:
        adb.shell("setprop persist.debug.perfetto.boottrace 0", check=False)


# --------------------------------------------------------------------------- #
# Baseline store = the regression gate
# --------------------------------------------------------------------------- #
FIELDS = ["timestamp", "build_fingerprint", "model", "serial", "metric", "value", "unit",
          "baseline", "limit", "status"]


@dataclass
class CheckResult:
    metric: str
    value: float
    unit: str
    baseline: Optional[float]
    limit: Optional[float]
    ok: bool
    warmup: str = ""      # e.g. "2/3" while the baseline is still being collected

    @property
    def message(self) -> str:
        if self.warmup:
            return (f"{self.metric} = {self.value:.2f}{self.unit} (collecting baseline: sample {self.warmup}, "
                    f"not gated yet)")
        if self.limit is None:
            return f"{self.metric} = {self.value:.2f}{self.unit} (no baseline yet - recorded as the first sample)"
        if self.baseline is None:
            verdict = "OK" if self.ok else "OVER LIMIT"
            return f"{verdict}: {self.metric} = {self.value:.2f}{self.unit}, absolute limit {self.limit:.2f}{self.unit}"
        verdict = "OK" if self.ok else "REGRESSION"
        return (f"{verdict}: {self.metric} = {self.value:.2f}{self.unit}, baseline {self.baseline:.2f}{self.unit}, "
                f"limit {self.limit:.2f}{self.unit}")


def regression_limit(baseline: float, tolerance: float, min_slack: float) -> float:
    """Allowed maximum = baseline * (1 + tolerance), but at least baseline + min_slack.

    ``min_slack`` matters when the baseline is tiny: 20% worse than 0.5% jank
    is 0.6% - pure noise would fail the build. The slack absorbs that noise.
    """
    return max(baseline * (1 + tolerance), baseline + min_slack)


class PerfStore:
    """Append-only CSV of every measurement: results/perf_history.csv"""

    def __init__(self, path: Path, build_fingerprint: str, model: str, serial: str, window: int = 5,
                 min_samples: int = 1):
        self.path = Path(path)
        self.build = build_fingerprint
        self.model = model
        self.serial = serial
        self.window = window  # baseline = median of the last N passing samples
        # Gate only once this many samples exist. One lucky first sample must not
        # become a baseline that every later (normal) run "regresses" against.
        self.min_samples = max(1, min_samples)

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def samples(self, metric: str) -> list[float]:
        # Only compare like with like: same metric, same device model,
        # and only samples that passed (a regression must not become the new normal).
        return [float(r["value"]) for r in self.rows()
                if r["metric"] == metric and r["model"] == self.model and r["status"] in ("pass", "first", "warmup")]

    def baseline(self, metric: str) -> Optional[float]:
        values = self.samples(metric)
        if len(values) < self.min_samples or not values:
            return None
        return statistics.median(values[-self.window:])

    def record_and_check(self, metric: str, value: float, unit: str = "",
                         tolerance: float = 0.20, min_slack: float = 0.0,
                         absolute_max: Optional[float] = None) -> CheckResult:
        base = self.baseline(metric)
        have = len(self.samples(metric))
        warmup = f"{have + 1}/{self.min_samples}" if base is None and self.min_samples > 1 else ""
        limits = []
        if base is not None:
            limits.append(regression_limit(base, tolerance, min_slack))   # relative gate
        if absolute_max is not None:
            limits.append(absolute_max)                                    # hard ceiling
        limit = min(limits) if limits else None
        ok = limit is None or value <= limit
        if base is None and ok:
            status = "warmup" if warmup else "first"
        else:
            status = "pass" if ok else "fail"
        self._append({
            "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
            "build_fingerprint": self.build, "model": self.model, "serial": self.serial,
            "metric": metric, "value": f"{value:.3f}", "unit": unit,
            "baseline": "" if base is None else f"{base:.3f}",
            "limit": "" if limit is None else f"{limit:.3f}", "status": status,
        })
        return CheckResult(metric, value, unit, base, limit, ok, warmup if base is None and ok else "")

    def _append(self, row: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        with self.path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=FIELDS)
            if new:
                writer.writeheader()
            writer.writerow(row)
