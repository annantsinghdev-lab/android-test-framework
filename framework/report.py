"""Run history and flaky-test detection.

Every pytest run appends one entry to ``results/history.json``::

    {"run_id": "...", "started": "...", "build": "<fingerprint>", "serial": "...",
     "tests": {"tests/device/test_smoke.py::test_boot_completed":
                  {"outcome": "passed", "attempts": ["failed", "passed"], "duration": 1.2}}}

A test is FLAKY when, for the same build, it both passed and failed:
  * inside one run  - it failed, was retried (pytest --reruns) and then passed;
  * across runs     - it passed in one run and failed in another.
Same code + same build + different result = the test (or the device) is
non-deterministic, not the product.

Usage:  python -m framework.report [--history results/history.json] [--build <fp>]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import tempfile
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

FAIL_OUTCOMES = {"failed", "error"}


# --------------------------------------------------------------------------- #
# Recording (used by the pytest plugin)
# --------------------------------------------------------------------------- #
@dataclass
class RunRecorder:
    history_path: Path
    build: str = "no-device"
    serial: str = ""
    model: str = ""
    run_id: str = field(default_factory=lambda: dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    started: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    tests: dict = field(default_factory=dict)

    def record(self, nodeid: str, when: str, outcome: str, duration: float = 0.0) -> None:
        """Feed every pytest report here (setup / call / teardown, including reruns).

        pytest-rerunfailures reports a failed attempt that will be retried with
        outcome == "rerun"; the final attempt has the normal outcome.
        """
        entry = self.tests.setdefault(nodeid, {"outcome": None, "attempts": [], "duration": 0.0})
        entry["duration"] = round(entry["duration"] + duration, 3)
        if outcome == "rerun":
            entry["attempts"].append("failed" if when == "call" else "error")
            entry["outcome"] = None  # will be retried
            return
        if when == "setup":
            if outcome == "skipped":
                entry["outcome"] = "skipped"
            elif outcome == "failed":
                entry["outcome"] = "error"
                entry["attempts"].append("error")
        elif when == "call":
            entry["outcome"] = outcome
            entry["attempts"].append(outcome)
        elif when == "teardown" and outcome == "failed":
            # e.g. the crash check found a FATAL EXCEPTION after the test body passed
            entry["outcome"] = "error"
            if entry["attempts"]:
                entry["attempts"][-1] = "error"
            else:
                entry["attempts"].append("error")

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "started": self.started, "build": self.build,
                "serial": self.serial, "model": self.model, "tests": self.tests}

    def save(self) -> None:
        history = load_history(self.history_path)
        history.append(self.to_dict())
        write_json_atomic(self.history_path, history)


def write_json_atomic(path: Path, data) -> None:
    """Write to a temp file then rename: a crash mid-write never corrupts history."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".history-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def load_history(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
@dataclass
class FlakyEntry:
    nodeid: str
    build: str
    runs: int
    passes: int
    fails: int
    recovered_by_retry: int  # runs where it failed then passed on rerun

    @property
    def fail_rate(self) -> float:
        return self.fails / self.runs if self.runs else 0.0


def flaky_tests(history: list[dict], build: Optional[str] = None) -> list[FlakyEntry]:
    stats: dict[tuple[str, str], dict] = defaultdict(lambda: {"runs": 0, "passes": 0, "fails": 0, "recovered": 0})
    for run in history:
        if build and run.get("build") != build:
            continue
        for nodeid, t in run.get("tests", {}).items():
            outcome = t.get("outcome")
            if outcome not in ("passed", "failed", "error"):
                continue  # skipped / unfinished
            s = stats[(nodeid, run.get("build", ""))]
            s["runs"] += 1
            if outcome == "passed":
                s["passes"] += 1
                if any(a in FAIL_OUTCOMES for a in t.get("attempts", [])):
                    s["recovered"] += 1
            else:
                s["fails"] += 1
    result = []
    for (nodeid, b), s in stats.items():
        if s["recovered"] or (s["passes"] and s["fails"]):
            result.append(FlakyEntry(nodeid, b, s["runs"], s["passes"], s["fails"], s["recovered"]))
    return sorted(result, key=lambda e: (-(e.fails + e.recovered_by_retry), e.nodeid))


def consistent_failures(history: list[dict], build: Optional[str] = None) -> list[str]:
    """Tests that failed in EVERY run of the build -> real regressions, not flakes."""
    seen: dict[str, list[str]] = defaultdict(list)
    for run in history:
        if build and run.get("build") != build:
            continue
        for nodeid, t in run.get("tests", {}).items():
            if t.get("outcome") in ("passed", "failed", "error"):
                seen[nodeid].append(t["outcome"])
    return sorted(n for n, outs in seen.items() if outs and all(o in FAIL_OUTCOMES for o in outs))


def format_report(history: list[dict], build: Optional[str] = None) -> str:
    runs = [r for r in history if not build or r.get("build") == build]
    lines = [f"Runs analysed: {len(runs)}" + (f" (build {build})" if build else " (all builds)")]
    flaky = flaky_tests(history, build)
    if flaky:
        lines.append("")
        lines.append("FLAKY TESTS (same build, both passed and failed):")
        lines.append(f"  {'test':<70} {'runs':>4} {'pass':>4} {'fail':>4} {'retry-saved':>11}")
        for e in flaky:
            lines.append(f"  {e.nodeid[-70:]:<70} {e.runs:>4} {e.passes:>4} {e.fails:>4} {e.recovered_by_retry:>11}")
    else:
        lines.append("No flaky tests detected.")
    broken = consistent_failures(history, build)
    if broken:
        lines.append("")
        lines.append("CONSISTENT FAILURES (failed in every run -> likely real regressions):")
        lines += [f"  {n}" for n in broken]
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Flaky-test report from results/history.json")
    ap.add_argument("--history", default="results/history.json")
    ap.add_argument("--build", default=None, help="only analyse runs of this build fingerprint")
    args = ap.parse_args(argv)
    print(format_report(load_history(Path(args.history)), args.build))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
