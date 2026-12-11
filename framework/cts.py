"""Run Android CTS modules with cts-tradefed and parse the result XML.

CTS (Compatibility Test Suite) is Google's official test suite that every
Android device must pass. It is driven by Trade Federation ("tradefed"):

    ./android-cts/tools/cts-tradefed run commandAndExit cts -m CtsGestureTestCases -s emulator-5554

Results land in ``android-cts/results/<timestamp>/test_result.xml``::

    <Result ...>
      <Build build_fingerprint="google/sdk_gphone64_x86_64/..." />
      <Summary pass="120" failed="2" modules_done="1" modules_total="1" />
      <Module name="CtsGestureTestCases" abi="x86_64" done="true" pass="120">
        <TestCase name="android.gesture.cts.GestureTest">
          <Test result="pass" name="testGetStrokes" />
          <Test result="fail" name="testBoundingBox">
            <Failure message="expected:<1> but was:<2>"><StackTrace>...</StackTrace></Failure>
          </Test>

Triage: every failure is also classified to a layer (APP / FRAMEWORK / HAL /
KERNEL / SELINUX / UNKNOWN) from its message and stack trace. If the test
process crashed, the tradefed logcat (``logs/<timestamp>/*.txt.gz``) is run
through framework.triage to find the crashing layer.

Usage:
    python -m framework.cts parse  <test_result.xml>
    python -m framework.cts triage <test_result.xml | results dir> [--logs DIR]
    python -m framework.cts run <android-cts dir> <module> [--serial S] [--test T]
"""
from __future__ import annotations

import argparse
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from framework import triage as tri
from framework.triage import Layer


@dataclass
class CtsFailure:
    module: str
    abi: str
    test: str
    message: str
    stack: str = ""


@dataclass
class CtsResult:
    fingerprint: str
    passed: int
    failed: int
    modules_done: int
    modules_total: int
    modules: dict[str, dict] = field(default_factory=dict)
    failures: list[CtsFailure] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.modules_done == self.modules_total

    def to_text(self) -> str:
        lines = [f"CTS build: {self.fingerprint}",
                 f"Modules done: {self.modules_done}/{self.modules_total} | pass {self.passed} | fail {self.failed}"]
        for name, m in self.modules.items():
            lines.append(f"  {name} [{m['abi']}] done={m['done']} pass={m['pass']} fail={m['fail']}")
        for f in self.failures:
            lines.append(f"  FAIL {f.module} {f.test}: {f.message[:200]}")
        return "\n".join(lines)


def parse_result_xml(path: Path) -> CtsResult:
    root = ET.parse(path).getroot()
    build = root.find("Build")
    summary = root.find("Summary")
    res = CtsResult(
        fingerprint=build.get("build_fingerprint", "") if build is not None else "",
        passed=int(summary.get("pass", 0)) if summary is not None else 0,
        failed=int(summary.get("failed", 0)) if summary is not None else 0,
        modules_done=int(summary.get("modules_done", 0)) if summary is not None else 0,
        modules_total=int(summary.get("modules_total", 0)) if summary is not None else 0,
    )
    for module in root.iter("Module"):
        name, abi = module.get("name", ""), module.get("abi", "")
        fails = 0
        for case in module.iter("TestCase"):
            for test in case.iter("Test"):
                if test.get("result") == "fail":
                    fails += 1
                    failure = test.find("Failure")
                    stack = failure.findtext("StackTrace", default="") if failure is not None else ""
                    res.failures.append(CtsFailure(
                        module=name, abi=abi, test=f"{case.get('name')}#{test.get('name')}",
                        message=failure.get("message", "") if failure is not None else "", stack=stack.strip()))
        res.modules[f"{abi} {name}"] = {"abi": abi, "done": module.get("done") == "true",
                                        "pass": int(module.get("pass", 0)), "fail": fails}
    return res


# ---------------------------------------------------------------- triage ----
HAL_HINTS = re.compile(r"android\.hardware\.|\bvendor\.[a-z]|ServiceSpecificException|HwBinder|"
                       r"\bIHw|HIDL|hwservicemanager|/vendor/|Status\(-?\d+, EX_SERVICE_SPECIFIC")
SYSTEM_DIED = re.compile(r"DeadSystemException|DeadSystemRuntimeException|system_server (died|crash)|"
                         r"DeadObjectException")
CRASHED = re.compile(r"Process crashed|Instrumentation run failed|Test run failed to complete|"
                     r"FATAL EXCEPTION|Native crash", re.I)
SELINUX_HINTS = re.compile(r"avc: denied|selinux|sepolicy|neverallow", re.I)
KERNEL_HINTS = re.compile(r"/proc/|/sys/|syscall|seccomp|kernel config|CONFIG_[A-Z0-9_]+", re.I)
# frames that belong to the test harness, not to the code under test
HARNESS_FRAME = re.compile(r"^(org\.junit|junit\.|androidx\.test|android\.test|java\.lang\.reflect|"
                           r"jdk\.internal|sun\.reflect|dalvik\.system|com\.android\.compatibility|"
                           r"com\.android\.tradefed|java\.lang\.Thread)")
FRAME = re.compile(r"^\s*at ([\w$.]+)\(")


@dataclass
class FailureTriage:
    failure: CtsFailure
    layer: Layer
    reason: str

    def to_text(self) -> str:
        return f"  [{self.layer.value.upper():9}] {self.failure.module} {self.failure.test}\n" \
               f"              why: {self.reason}\n" \
               f"              msg: {self.failure.message[:160]}"


def first_product_frame(stack: str) -> Optional[str]:
    """First stack frame that is neither the test harness nor the CTS test itself."""
    for line in stack.splitlines():
        m = FRAME.match(line)
        if not m:
            continue
        frame = m.group(1)
        if HARNESS_FRAME.match(frame) or ".cts." in frame or frame.startswith("android.cts"):
            continue
        return frame
    return None


def classify_failure(f: CtsFailure, log_result: Optional[tri.TriageResult] = None) -> FailureTriage:
    """Decide which layer a single CTS failure most likely belongs to.

    Order matters: crash evidence from logs beats text guesses; HAL hints beat
    framework hints (a HAL error surfaces *through* a framework API)."""
    text = f"{f.message}\n{f.stack}"
    if CRASHED.search(text) and log_result and log_result.primary:
        return FailureTriage(f, log_result.layer, "process crashed; device logs say: " + log_result.summary())
    if SYSTEM_DIED.search(text):
        return FailureTriage(f, Layer.FRAMEWORK, "system_server died / binder to system is dead")
    m = HAL_HINTS.search(text)
    if m:
        return FailureTriage(f, Layer.HAL, f"HAL / vendor interface in the error ('{m.group(0)}')")
    if SELINUX_HINTS.search(text) or "SELinux" in f.module or "Sepolicy" in f.module:
        return FailureTriage(f, Layer.SELINUX, "SELinux policy check failed")
    if KERNEL_HINTS.search(text) or "Kernel" in f.module:
        return FailureTriage(f, Layer.KERNEL, "kernel interface/config checked by the test")
    if CRASHED.search(text):
        return FailureTriage(f, Layer.APP, "test process crashed (no device logs to look deeper)")
    frame = first_product_frame(f.stack)
    if frame and (frame.startswith(("android.", "com.android.internal.", "com.android.server."))):
        return FailureTriage(f, Layer.FRAMEWORK, f"exception thrown inside framework code ({frame})")
    if frame:
        return FailureTriage(f, Layer.APP, f"exception thrown in app/library code ({frame})")
    return FailureTriage(f, Layer.UNKNOWN,
                         "plain assertion in the test: behaviour differs from what CTS expects - "
                         "read message, then logcat around the test time")


def find_logs_dir(xml: Path) -> Optional[Path]:
    """tradefed layout: android-cts/results/<ts>/test_result.xml  ->  android-cts/logs/<ts>/"""
    xml = Path(xml)
    candidate = xml.parent.parent.parent / "logs" / xml.parent.name
    return candidate if candidate.is_dir() else None


def triage_result(result: CtsResult, logs_dir: Optional[Path] = None) -> list[FailureTriage]:
    log_result = tri.triage_paths([logs_dir]) if logs_dir and Path(logs_dir).is_dir() else None
    return [classify_failure(f, log_result) for f in result.failures]


def triage_text(triaged: list[FailureTriage]) -> str:
    if not triaged:
        return "No failures to triage."
    counts: dict[str, int] = {}
    for t in triaged:
        counts[t.layer.value.upper()] = counts.get(t.layer.value.upper(), 0) + 1
    head = "Failure triage by layer: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    return "\n".join([head] + [t.to_text() for t in triaged])


def _newest_xml(folder: Path) -> Optional[Path]:
    """Newest test_result.xml anywhere under ``folder`` (by modification time).

    Older CTS writes results/<timestamp>/test_result.xml; CTS 15's console
    can nest it one level deeper, so search the whole tree."""
    folder = Path(folder)
    found = list(folder.rglob("test_result.xml")) if folder.is_dir() else []
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def latest_result(cts_root: Path) -> Optional[Path]:
    return _newest_xml(Path(cts_root) / "results")


def tradefed_command(cts_root: Path, module: str, serial: Optional[str] = None,
                     test: Optional[str] = None, extra: Optional[list[str]] = None) -> list[str]:
    tradefed = Path(cts_root) / "tools" / "cts-tradefed"
    cmd = [str(tradefed), "run", "commandAndExit", "cts", "-m", module]
    if test:
        cmd += ["-t", test]
    if serial:
        cmd += ["-s", serial]
    return cmd + list(extra or [])


def run_module(cts_root: Path, module: str, serial: Optional[str] = None, test: Optional[str] = None,
               timeout: float = 3 * 3600, extra: Optional[list[str]] = None) -> tuple[CtsResult, Path]:
    before = latest_result(cts_root)
    before_mtime = before.stat().st_mtime if before else 0.0
    subprocess.run(tradefed_command(cts_root, module, serial, test, extra), timeout=timeout, check=False)
    xml = latest_result(cts_root)
    if not xml or xml.stat().st_mtime <= before_mtime:
        raise FileNotFoundError(f"tradefed wrote no new test_result.xml under {cts_root}/results "
                                f"(is the device visible to adb? is java 11+ installed?)")
    return parse_result_xml(xml), xml


def _resolve_xml(target: Path) -> Path:
    target = Path(target)
    if target.is_dir():
        found = latest_result(target) or _newest_xml(target)
        if not found:
            raise FileNotFoundError(f"no test_result.xml under {target}")
        return found
    return target


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run / parse Android CTS results")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse")
    p.add_argument("xml")
    t = sub.add_parser("triage", help="classify each failure to app/framework/HAL/kernel")
    t.add_argument("xml", help="test_result.xml, a results/<ts> dir or the android-cts dir")
    t.add_argument("--logs", help="tradefed logs dir (default: android-cts/logs/<same timestamp>)")
    r = sub.add_parser("run")
    r.add_argument("cts_root", help="path to the unzipped android-cts folder")
    r.add_argument("module", help="e.g. CtsGestureTestCases")
    r.add_argument("--serial")
    r.add_argument("--test", help="one class or class#method")
    r.add_argument("extra", nargs="*", help="extra tradefed args after --, e.g. -- --skip-preconditions")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        result, xml = run_module(Path(args.cts_root), args.module, args.serial, args.test, extra=args.extra)
    else:
        xml = _resolve_xml(Path(args.xml))
        result = parse_result_xml(xml)
    print(result.to_text())
    if args.cmd in ("run", "triage") and result.failures:
        logs = Path(args.logs) if getattr(args, "logs", None) else find_logs_dir(xml)
        print()
        print(f"(device logs: {logs or 'not found'})")
        print(triage_text(triage_result(result, logs)))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
