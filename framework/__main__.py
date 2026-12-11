"""Command-line helpers. Works on Windows, macOS and Linux.

    python -m framework devices                    list connected devices
    python -m framework info [--serial S]          build info of a device
    python -m framework loop --runs 5 [-- pytest args]   run the suite N times, then flaky report
    python -m framework all-devices [-- pytest args]     one pytest per device, in parallel
    python -m framework perfetto out.perfetto-trace [--seconds 10]
    python -m framework triage <log file or folder>
    python -m framework report                     flaky-test report
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from framework import device as dev
from framework import perf, report, triage
from framework.adb import Adb, list_devices


def _split(argv):
    """Everything after a bare '--' is passed straight to pytest."""
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, []


def cmd_devices(_):
    devices = list_devices()
    if not devices:
        print("no devices. Start an emulator or plug in a phone with USB debugging enabled.")
    for d in devices:
        print(f"{d.serial:<24} {d.state:<14} {d.details.get('model', '')}")
    return 0


def cmd_info(args):
    adb = Adb(args.serial or _only_device())
    info = dev.build_info(adb)
    for k, v in info.as_dict().items():
        print(f"{k:<16} {v}")
    return 0


def _only_device() -> str:
    ready = [d.serial for d in list_devices() if d.ready]
    if len(ready) != 1:
        sys.exit(f"need exactly one ready device (found {ready}); pass --serial")
    return ready[0]


def cmd_loop(args, pytest_args):
    """Run the suite N times -> enough history to spot flaky tests."""
    base = [sys.executable, "-m", "pytest", "--reruns", "1", "--results-dir", args.results_dir]
    for i in range(1, args.runs + 1):
        print(f"\n######## run {i}/{args.runs} ########", flush=True)
        subprocess.run(base + (pytest_args or ["tests/device"]))
    print("\n" + report.format_report(report.load_history(Path(args.results_dir) / "history.json")))
    return 0


def cmd_all_devices(args, pytest_args):
    """Device farm in miniature: one pytest process per device, all at the same time."""
    serials = [d.serial for d in list_devices() if d.ready]
    if not serials:
        sys.exit("no ready devices")
    procs = {}
    for s in serials:
        out_dir = Path(args.results_dir) / s.replace(":", "_")
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "pytest", "--serial", s, "--results-dir", str(out_dir),
               "--junitxml", str(out_dir / "report.xml")] + (pytest_args or ["tests/device"])
        log = open(out_dir / "pytest_output.txt", "w", encoding="utf-8")
        print(f"started {s}: {' '.join(cmd[2:])}")
        procs[s] = (subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT), log)
    worst = 0
    for s, (p, log) in procs.items():
        code = p.wait()
        log.close()
        worst = max(worst, code)
        print(f"{s:<24} {'PASS' if code == 0 else f'FAIL (exit {code})'}   -> {Path(args.results_dir) / s}")
    return worst


def cmd_perfetto(args):
    adb = Adb(args.serial or _only_device())
    out = perf.capture_perfetto(adb, Path(args.out), duration_s=args.seconds, sdk=dev.build_info(adb).sdk)
    print(f"trace saved to {out} - open it at https://ui.perfetto.dev")
    return 0


def main(argv=None):
    argv, pytest_args = _split(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="python -m framework")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices")
    p = sub.add_parser("info"); p.add_argument("--serial")
    p = sub.add_parser("loop"); p.add_argument("--runs", type=int, default=5); p.add_argument("--results-dir", default="results")
    p = sub.add_parser("all-devices"); p.add_argument("--results-dir", default="results")
    p = sub.add_parser("perfetto"); p.add_argument("out"); p.add_argument("--seconds", type=int, default=10); p.add_argument("--serial")
    p = sub.add_parser("triage"); p.add_argument("paths", nargs="+")
    p = sub.add_parser("report"); p.add_argument("--history", default="results/history.json"); p.add_argument("--build")
    args = ap.parse_args(argv)

    if args.cmd == "devices":
        return cmd_devices(args)
    if args.cmd == "info":
        return cmd_info(args)
    if args.cmd == "loop":
        return cmd_loop(args, pytest_args)
    if args.cmd == "all-devices":
        return cmd_all_devices(args, pytest_args)
    if args.cmd == "perfetto":
        return cmd_perfetto(args)
    if args.cmd == "triage":
        return triage.main(args.paths)
    if args.cmd == "report":
        return report.main(["--history", args.history] + (["--build", args.build] if args.build else []))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
