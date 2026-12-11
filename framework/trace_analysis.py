"""Read NUMBERS out of Perfetto traces with Perfetto's own Trace Processor.

A Perfetto trace is a big binary file. Trace Processor (Google's tool) loads
it into an in-memory SQL database, and we query it with SQL. The Python
package ``perfetto`` starts Trace Processor for us; on first use it
downloads the ``trace_processor_shell`` binary (set $PERFETTO_TP_BIN to use a
local copy instead).

Two analyses:

* ``frame_stats(trace, package)``  -> jank of one app from the trace
    - preferred source: the Android FRAME TIMELINE (Android 12+). SurfaceFlinger
      records, for every frame, when it was expected and when it actually
      arrived, and classifies late frames ("App Deadline Missed", ...).
      We use Perfetto's standard-library function android_is_app_jank_type()
      so "janky" means exactly what Google's tools mean.
    - fallback: Choreographer#doFrame slices (the app's per-frame work on its
      main thread) longer than one 60 Hz frame (16.67 ms).
    - plus the longest main-thread slices: the "why" behind the jank.

* ``boot_phases(trace, home_package)`` -> boot timeline from a BOOT TRACE
    Perfetto timestamps are nanoseconds since the kernel started (CLOCK_BOOTTIME),
    so the moment a process first appears in a boot trace IS its boot time.
    Linux keeps only the LAST 15 characters of a process name
    ("s.nexuslauncher"), so we match names as suffixes of the full package.

Usage:  python -m framework.trace_analysis frames <trace> <package>
        python -m framework.trace_analysis boot <trace> [home-package]
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

FRAME_BUDGET_MS = 1000 / 60  # 16.67 ms at 60 Hz


def open_trace(trace: Path):
    """Start Trace Processor on a trace file. Raises ImportError if 'perfetto' is missing."""
    from perfetto.trace_processor import TraceProcessor, TraceProcessorConfig

    config = TraceProcessorConfig(bin_path=os.environ.get("PERFETTO_TP_BIN") or None)
    return TraceProcessor(trace=str(trace), config=config)


def _rows(tp, sql: str) -> list:
    return list(tp.query(sql))


def _process_match(package: str, alias: str = "p") -> str:
    """SQL condition: process row `alias` is `package` (full cmdline, or truncated name suffix)."""
    pkg = package.replace("'", "''")
    return (f"({alias}.cmdline = '{pkg}' OR {alias}.name = '{pkg}' OR "
            f"(length({alias}.name) >= 8 AND substr('{pkg}', -length({alias}.name)) = {alias}.name))")


# --------------------------------------------------------------------------- #
# Jank
# --------------------------------------------------------------------------- #
@dataclass
class SliceInfo:
    name: str
    dur_ms: float


@dataclass
class FrameStats:
    package: str
    source: str            # "frametimeline" | "choreographer" | "none"
    total_frames: int
    janky_frames: int
    p50_ms: Optional[float] = None
    p90_ms: Optional[float] = None
    p99_ms: Optional[float] = None
    jank_types: dict = field(default_factory=dict)
    longest_main_thread_slices: list = field(default_factory=list)

    @property
    def janky_percent(self) -> float:
        return 100.0 * self.janky_frames / self.total_frames if self.total_frames else 0.0

    def to_text(self) -> str:
        lines = [f"Perfetto frame analysis for {self.package} (source: {self.source})",
                 f"  frames: {self.total_frames}, janky: {self.janky_frames} ({self.janky_percent:.1f}%)"]
        if self.p50_ms is not None:
            lines.append(f"  frame duration p50 {self.p50_ms:.1f} ms, p90 {self.p90_ms:.1f} ms, p99 {self.p99_ms:.1f} ms")
        if self.jank_types:
            lines.append("  jank types: " + ", ".join(f"{k}={v}" for k, v in self.jank_types.items()))
        if self.longest_main_thread_slices:
            lines.append("  longest main-thread work (what blocked frames):")
            lines += [f"    {s.dur_ms:7.1f} ms  {s.name}" for s in self.longest_main_thread_slices]
        return "\n".join(lines)


def _percentile(sorted_values: list, pct: float) -> Optional[float]:
    if not sorted_values:
        return None
    k = max(0, min(len(sorted_values) - 1, round(pct / 100 * (len(sorted_values) - 1))))
    return sorted_values[k]


def frame_stats_from_tp(tp, package: str, top_slices: int = 5) -> FrameStats:
    match = _process_match(package)
    # 1) Frame timeline (Android 12+), Google's jank classification
    rows = _rows(tp, f"""
        INCLUDE PERFETTO MODULE android.frames.jank_type;
        SELECT a.dur AS dur, a.jank_type AS jank_type,
               android_is_app_jank_type(a.jank_type) AS app_jank
        FROM actual_frame_timeline_slice a JOIN process p USING (upid)
        WHERE {match}""")
    if rows:
        durs = sorted(r.dur / 1e6 for r in rows)
        types: dict = {}
        for r in rows:
            if r.jank_type and r.jank_type != "None":
                types[r.jank_type] = types.get(r.jank_type, 0) + 1
        stats = FrameStats(package, "frametimeline", len(rows), sum(1 for r in rows if r.app_jank),
                           _percentile(durs, 50), _percentile(durs, 90), _percentile(durs, 99), types)
    else:
        # 2) Fallback: Choreographer#doFrame on the app's main thread
        rows = _rows(tp, f"""
            SELECT s.dur AS dur FROM slice s
            JOIN thread_track tt ON s.track_id = tt.id
            JOIN thread t USING (utid) JOIN process p USING (upid)
            WHERE s.name GLOB 'Choreographer#doFrame*' AND t.tid = p.pid AND {match}""")
        durs = sorted(r.dur / 1e6 for r in rows)
        stats = FrameStats(package, "choreographer" if rows else "none", len(rows),
                           sum(1 for d in durs if d > FRAME_BUDGET_MS),
                           _percentile(durs, 50), _percentile(durs, 90), _percentile(durs, 99))
    # 3) What did the main thread spend the most time on?
    top = _rows(tp, f"""
        SELECT s.name AS name, s.dur AS dur FROM slice s
        JOIN thread_track tt ON s.track_id = tt.id
        JOIN thread t USING (utid) JOIN process p USING (upid)
        WHERE t.tid = p.pid AND {match} AND s.depth = 0
        ORDER BY s.dur DESC LIMIT {int(top_slices)}""")
    stats.longest_main_thread_slices = [SliceInfo(r.name, round(r.dur / 1e6, 2)) for r in top]
    return stats


def frame_stats(trace: Path, package: str) -> FrameStats:
    tp = open_trace(trace)
    try:
        return frame_stats_from_tp(tp, package)
    finally:
        tp.close()


# --------------------------------------------------------------------------- #
# Boot
# --------------------------------------------------------------------------- #
@dataclass
class BootPhases:
    phases: dict  # phase -> seconds since kernel start
    trace_start_s: float
    events: dict = field(default_factory=dict)  # boot_progress_* from the events log, if recorded
    before_trace: list = field(default_factory=list)  # phases already running when tracing began

    def to_text(self) -> str:
        lines = [f"Perfetto boot timeline (seconds since kernel start; trace began at {self.trace_start_s:.2f}s)"]
        for name in self.before_trace:
            lines.append(f"  <{self.trace_start_s:6.2f}s  {name}  (already running when the trace started)")
        for name, sec in sorted({**self.phases, **self.events}.items(), key=lambda kv: kv[1]):
            lines.append(f"  {sec:7.2f}s  {name}")
        return "\n".join(lines)


# Native daemons started by init: only a process whose PARENT is init (pid 1)
# counts. Zygote's own forked children briefly carry the name "zygote64",
# and a child forked at 17 s must not be reported as "zygote started at 17 s".
STARTED_BY_INIT = {"zygote_start", "surfaceflinger_start"}

BOOT_PROCESSES = {
    "zygote_start": "zygote64",
    "surfaceflinger_start": "/system/bin/surfaceflinger",
    "system_server_start": "system_server",
    "systemui_start": "com.android.systemui",
}


def boot_phases_from_tp(tp, home_package: Optional[str] = None) -> BootPhases:
    wanted = dict(BOOT_PROCESSES)
    if home_package:
        wanted["launcher_start"] = home_package
    phases, before = {}, []
    for phase, pkg in wanted.items():
        where = _process_match(pkg)
        if phase in STARTED_BY_INIT:
            where += " AND p.parent_upid IN (SELECT upid FROM process WHERE pid = 1)"
        rows = _rows(tp, f"SELECT MIN(p.start_ts) AS ts, COUNT(*) AS n, "
                         f"SUM(p.start_ts IS NULL) AS already FROM process p WHERE {where}")
        if not rows or not rows[0].n:
            continue
        if rows[0].already:
            # alive when the trace began: its start time is not in this trace
            before.append(phase)
        elif rows[0].ts is not None:
            phases[phase] = round(rows[0].ts / 1e9, 3)
    # Boot animation END = the moment the user sees the UI instead of the logo
    rows = _rows(tp, "SELECT MAX(end_ts) AS ts FROM process WHERE name GLOB '*bootanim*' OR cmdline GLOB '*bootanim*'")
    if rows and rows[0].ts is not None:
        phases["bootanimation_end"] = round(rows[0].ts / 1e9, 3)
    # boot_progress_* events (only if the trace config recorded the events log)
    events = {}
    try:
        for r in _rows(tp, "SELECT tag, MIN(ts) AS ts FROM android_logs "
                           "WHERE tag GLOB 'boot_progress_*' OR tag = 'sf_stop_bootanim' GROUP BY tag"):
            events[r.tag] = round(r.ts / 1e9, 3)
    except Exception:
        pass
    start = _rows(tp, "SELECT trace_start() AS ts")[0].ts / 1e9
    return BootPhases(phases, round(start, 3), events, before)


def boot_phases(trace: Path, home_package: Optional[str] = None) -> BootPhases:
    tp = open_trace(trace)
    try:
        return boot_phases_from_tp(tp, home_package)
    finally:
        tp.close()


def main(argv: Optional[list] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 3 and argv[0] == "frames":
        print(frame_stats(Path(argv[1]), argv[2]).to_text())
        return 0
    if len(argv) >= 2 and argv[0] == "boot":
        print(boot_phases(Path(argv[1]), argv[2] if len(argv) > 2 else None).to_text())
        return 0
    print(__doc__.split("Usage:")[1])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
