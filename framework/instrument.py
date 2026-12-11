"""Run on-device instrumentation tests (Espresso / AndroidJUnitRunner) from Python.

``adb shell am instrument -w -r <test-pkg>/<runner>`` runs the Java tests
INSIDE the app's process on the device. ``-w`` waits for them to finish,
``-r`` prints machine-readable "raw" status lines, which this module parses:

    INSTRUMENTATION_STATUS: class=com.annant.counter.CounterEspressoTest
    INSTRUMENTATION_STATUS: test=incrementsOnClick
    INSTRUMENTATION_STATUS_CODE: 1          <- test started
    ...
    INSTRUMENTATION_STATUS_CODE: 0          <- test passed  (-2 failed, -1 error,
                                               -3 ignored, -4 assumption failure)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from framework.adb import Adb

STATUS = {0: "passed", -1: "error", -2: "failed", -3: "skipped", -4: "skipped"}
DEFAULT_RUNNER = "androidx.test.runner.AndroidJUnitRunner"


@dataclass
class InstrumentationTest:
    cls: str
    name: str
    outcome: str
    stack: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.cls}#{self.name}"


@dataclass
class InstrumentationResult:
    tests: list[InstrumentationTest] = field(default_factory=list)
    run_error: Optional[str] = None   # e.g. "Process crashed." / runner not found
    raw: str = ""

    @property
    def passed(self) -> list[InstrumentationTest]:
        return [t for t in self.tests if t.outcome == "passed"]

    @property
    def failed(self) -> list[InstrumentationTest]:
        return [t for t in self.tests if t.outcome in ("failed", "error")]

    @property
    def ok(self) -> bool:
        return not self.run_error and not self.failed and bool(self.tests)


def parse_instrumentation(raw: str) -> InstrumentationResult:
    result = InstrumentationResult(raw=raw)
    current: dict[str, str] = {}
    key: Optional[str] = None
    for line in raw.splitlines():
        if line.startswith("INSTRUMENTATION_STATUS: "):
            k, _, v = line[len("INSTRUMENTATION_STATUS: "):].partition("=")
            current[k] = v
            key = k
        elif line.startswith("INSTRUMENTATION_STATUS_CODE: "):
            code = int(line.split(":", 1)[1].strip())
            if code != 1 and "test" in current:   # 1 = "started", others = result
                result.tests.append(InstrumentationTest(
                    cls=current.get("class", ""), name=current["test"],
                    outcome=STATUS.get(code, "error"), stack=current.get("stack", "").strip()))
            current, key = {}, None
        elif line.startswith("INSTRUMENTATION_RESULT: "):
            k, _, v = line[len("INSTRUMENTATION_RESULT: "):].partition("=")
            if k == "shortMsg":
                result.run_error = v
            key = None
        elif line.startswith("INSTRUMENTATION_FAILED") or line.startswith("INSTRUMENTATION_ABORTED"):
            result.run_error = result.run_error or line.strip()
        elif line.startswith("INSTRUMENTATION_CODE: "):
            key = None
        elif key is not None:
            current[key] += "\n" + line   # multi-line value (stack traces)
    return result


def is_installed(adb: Adb, package: str) -> bool:
    return f"package:{package}" in adb.shell(f"pm list packages {package}", check=False).split()


def run_instrumentation(adb: Adb, test_package: str, runner: str = DEFAULT_RUNNER,
                        test_class: Optional[str] = None, timeout: float = 600,
                        coverage: bool = False) -> InstrumentationResult:
    args = ""
    if test_class:
        args += f" -e class {test_class}"
    if coverage:
        args += " -e coverage true"
    raw = adb.shell(f"am instrument -w -r{args} {test_package}/{runner}", timeout=timeout, check=False)
    return parse_instrumentation(raw)
