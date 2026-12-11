"""Failure triage: guess WHICH LAYER of Android caused a failure.

Android is a stack. From top to bottom:

    App          (your APK, Java/Kotlin, runs in its own process)
    Framework    (system_server: ActivityManager, WindowManager...; plus
                  native system daemons such as surfaceflinger)
    HAL          (vendor "drivers in user space": camera, audio, sensors...
                  processes named android.hardware.* or vendor.*)
    Kernel       (Linux kernel + kernel drivers)

Each layer fails with a recognisable "signature" in the logs. This module
scans logcat / tombstones / dmesg text with pattern rules and returns the
most likely layer plus the exact evidence line. It is a FIRST GUESS to save
a human time, not a final verdict.

Run it by hand:  python -m framework.triage results/failures/<test>/
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional


class Layer(str, Enum):
    KERNEL = "kernel"
    HAL = "hal"
    FRAMEWORK = "framework"
    APP = "app"
    SELINUX = "selinux"
    UNKNOWN = "unknown"


# Lower number = deeper in the stack = more likely the ROOT cause when
# several signatures appear together (a HAL crash often makes
# system_server crash too, which then makes apps crash).
PRIORITY = {
    "kernel_panic": 0,
    "hal_native_crash": 1,
    "framework_crash": 2,
    "framework_native_crash": 2,
    "watchdog": 2,
    "framework_anr": 2,
    "app_crash": 3,
    "app_native_crash": 3,
    "anr": 4,
    "selinux_denial": 5,
}

# Native system daemons that belong to the framework layer.
FRAMEWORK_NATIVE = {
    "system_server", "surfaceflinger", "servicemanager", "hwservicemanager",
    "vndservicemanager", "zygote", "zygote64", "app_process", "app_process64",
    "mediaserver", "cameraserver", "audioserver", "media.codec", "media.extractor",
    "media.swcodec", "netd", "installd", "vold", "lmkd", "logd", "statsd", "init",
}

KERNEL_RE = re.compile(
    r"Kernel panic|Unable to handle kernel|kernel BUG at|Internal error: Oops|"
    r"BUG: (?:soft|hard) lockup|watchdog: BUG:|BUG: KASAN|BUG: scheduling while atomic"
)
FATAL_SYSTEM_RE = re.compile(r"FATAL EXCEPTION IN SYSTEM PROCESS")
WATCHDOG_RE = re.compile(r"WATCHDOG KILLING SYSTEM PROCESS|Watchdog: \*\*\*|"
                         r"Exit zygote because system server .*has died|"
                         r"System server process \d+ has died")
FATAL_APP_RE = re.compile(r"FATAL EXCEPTION: ")
PROCESS_RE = re.compile(r"Process: ([\w.:]+), PID: (\d+)")
NATIVE_SIGNAL_RE = re.compile(r"Fatal signal \d+ \((SIG\w+)\).*\bpid \d+ \(([^)]+)\)")
TOMBSTONE_CMD_RE = re.compile(r">>> (.+?) <<<")
CMDLINE_RE = re.compile(r"\bCmdline: (\S+)")
ANR_RE = re.compile(r"ANR in ([\w.:]+)")
# Denials that the tracing daemons themselves trigger on locked "user" builds
# while a Perfetto trace runs (e.g. traced_probes reading tracefs/current_tracer).
# Expected and harmless: counting them would blame SELinux for every perf test.
BENIGN_SELINUX_SCONTEXTS = {"traced_probes", "traced", "perfetto", "traced_perf"}
AVC_RE = re.compile(r"avc:\s+denied\s+\{([^}]*)\}.*?scontext=(\S+).*?tcontext=(\S+)")


@dataclass
class Finding:
    layer: Layer
    rule: str
    evidence: str
    line_no: int
    source: str
    process: Optional[str] = None

    @property
    def priority(self) -> int:
        return PRIORITY.get(self.rule, 9)

    def describe(self) -> str:
        proc = f" [{self.process}]" if self.process else ""
        return f"{self.layer.value.upper()} via {self.rule}{proc} - {self.source}:{self.line_no}: {self.evidence}"


@dataclass
class TriageResult:
    layer: Layer
    findings: list[Finding] = field(default_factory=list)

    @property
    def primary(self) -> Optional[Finding]:
        return self.findings[0] if self.findings else None

    def summary(self) -> str:
        if not self.primary:
            return ("UNKNOWN - no crash/ANR/kernel/SELinux signature in the logs. "
                    "Likely a test assertion or timing problem: read the test log.")
        p = self.primary
        proc = f" in {p.process}" if p.process else ""
        return f"{self.layer.value.upper()} ({p.rule}{proc}) - evidence: {p.evidence}"

    def to_text(self) -> str:
        lines = [f"Likely layer: {self.layer.value.upper()}", f"Summary: {self.summary()}", ""]
        if self.findings:
            lines.append("All findings (most likely root cause first):")
            lines += [f"  {i}. {f.describe()}" for i, f in enumerate(self.findings, 1)]
        return "\n".join(lines) + "\n"


def classify_native_process(process: str) -> tuple[Layer, str]:
    """Decide the layer of a process that died with a native signal (SIGSEGV...)."""
    name = process.strip()
    base = name.rsplit("/", 1)[-1]
    if (name.startswith(("android.hardware.", "vendor.")) or "/vendor/" in name
            or base.startswith(("android.hardware.", "vendor."))):
        return Layer.HAL, "hal_native_crash"
    if base in FRAMEWORK_NATIVE or name.startswith("/system/bin/"):
        return Layer.FRAMEWORK, "framework_native_crash"
    return Layer.APP, "app_native_crash"


def triage_text(text: str, source: str = "log") -> list[Finding]:
    """Scan one log text and return every signature found."""
    findings: list[Finding] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        n = i + 1
        stripped = line.strip()
        if KERNEL_RE.search(line):
            findings.append(Finding(Layer.KERNEL, "kernel_panic", stripped, n, source, "kernel"))
            continue
        if FATAL_SYSTEM_RE.search(line):
            findings.append(Finding(Layer.FRAMEWORK, "framework_crash", stripped, n, source, "system_server"))
            continue
        if WATCHDOG_RE.search(line):
            findings.append(Finding(Layer.FRAMEWORK, "watchdog", stripped, n, source, "system_server"))
            continue
        if FATAL_APP_RE.search(line):
            # The crashing process is named on one of the next few lines:
            #   AndroidRuntime: FATAL EXCEPTION: main
            #   AndroidRuntime: Process: com.example.app, PID: 4242
            process = None
            for nxt in lines[i + 1:i + 6]:
                m = PROCESS_RE.search(nxt)
                if m:
                    process = m.group(1)
                    break
            if process == "system_server":
                findings.append(Finding(Layer.FRAMEWORK, "framework_crash", stripped, n, source, process))
            else:
                findings.append(Finding(Layer.APP, "app_crash", stripped, n, source, process))
            continue
        m = NATIVE_SIGNAL_RE.search(line)
        if m:
            process = m.group(2)
            layer, rule = classify_native_process(process)
            findings.append(Finding(layer, rule, stripped, n, source, process.rsplit("/", 1)[-1]))
            continue
        # Tombstone header:  pid: 812, tid: 812, name: camera  >>> /vendor/bin/hw/android.hardware... <<<
        # Newer tombstones:  Cmdline: /vendor/bin/hw/android.hardware...
        m = TOMBSTONE_CMD_RE.search(line) if "pid:" in line else CMDLINE_RE.search(line)
        if m:
            process = m.group(1).split()[0]
            layer, rule = classify_native_process(process)
            findings.append(Finding(layer, rule, stripped, n, source, process.rsplit("/", 1)[-1]))
            continue
        m = ANR_RE.search(line)
        if m:
            findings.append(Finding(Layer.APP, "anr", stripped, n, source, m.group(1)))
            continue
        m = AVC_RE.search(line)
        if m:
            scontext = m.group(2).split(":")[2] if m.group(2).count(":") >= 2 else m.group(2)
            if scontext in BENIGN_SELINUX_SCONTEXTS:
                continue
            findings.append(Finding(Layer.SELINUX, "selinux_denial", stripped, n, source, scontext))
    return findings


# --------------------------------------------------------------------------- #
# dumpsys dropbox: Android's own crash archive (readable WITHOUT root)
# --------------------------------------------------------------------------- #
# DropBoxManager keeps a copy of every app crash, ANR, system_server crash,
# watchdog and native tombstone. `adb shell dumpsys dropbox --print <date>`
# prints them. Each entry starts with a header line:
#     2026-12-11 10:15:02 data_app_crash (text, 1520 bytes)
DROPBOX_HEADER_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (\S+) \(")
NATIVE_PATH_RE = re.compile(r"(/(?:vendor|system|apex|odm)/\S+?)(?=[\s<>\x00]|$)|"
                            r"\b(android\.hardware\.[\w.@-]+|vendor\.[\w.@-]+)")

# tag -> (layer, rule) for Java-level entries; native/kernel entries are classified from their body
DROPBOX_TAGS = {
    "data_app_crash": (Layer.APP, "app_crash"),
    "system_app_crash": (Layer.APP, "app_crash"),
    "data_app_anr": (Layer.APP, "anr"),
    "system_app_anr": (Layer.APP, "anr"),
    "system_server_crash": (Layer.FRAMEWORK, "framework_crash"),
    "system_server_watchdog": (Layer.FRAMEWORK, "watchdog"),
    "system_server_anr": (Layer.FRAMEWORK, "framework_anr"),
}
DROPBOX_NATIVE = ("data_app_native_crash", "system_app_native_crash", "system_server_native_crash",
                  "SYSTEM_TOMBSTONE", "SYSTEM_TOMBSTONE_PROTO", "SYSTEM_TOMBSTONE_PROTO_WITH_HEADERS")
DROPBOX_KERNEL = ("SYSTEM_LAST_KMSG", "SYSTEM_RECOVERY_KMSG", "SYSTEM_RESTART", "SYSTEM_BOOT")


@dataclass
class DropboxEntry:
    time: str      # "YYYY-MM-DD HH:MM:SS" in device local time
    tag: str
    header: str
    body: str


def parse_dropbox(text: str) -> list[DropboxEntry]:
    entries: list[DropboxEntry] = []
    for line in text.splitlines():
        m = DROPBOX_HEADER_RE.match(line)
        if m:
            entries.append(DropboxEntry(m.group(1), m.group(2), line.strip(), ""))
        elif entries and not line.startswith("========"):
            entries[-1].body += line + "\n"
    return entries


def entries_since(entries: list[DropboxEntry], since: str) -> list[DropboxEntry]:
    """Keep entries at or after ``since`` ("YYYY-MM-DD HH:MM:SS"; string order = time order)."""
    return [e for e in entries if e.time >= since]


def triage_dropbox(text: str, source: str = "dropbox") -> list[Finding]:
    findings: list[Finding] = []
    for i, e in enumerate(parse_dropbox(text), 1):
        proc_m = re.search(r"^Process: ([\w.:/@-]+)", e.body, re.MULTILINE)
        process = proc_m.group(1) if proc_m else None
        if e.tag in DROPBOX_TAGS:
            layer, rule = DROPBOX_TAGS[e.tag]
            if e.tag.startswith("system_server"):
                process = "system_server"
            findings.append(Finding(layer, rule, e.header, i, source, process))
        elif e.tag in DROPBOX_NATIVE:
            body_findings = [f for f in triage_text(e.body, source) if f.rule.endswith("native_crash")]
            if body_findings:
                findings.extend(body_findings)
                continue
            # Binary (proto) tombstones: pull the crashing binary's path out of the readable strings
            m = NATIVE_PATH_RE.search(e.body)
            name = (m.group(1) or m.group(2)) if m else (process or "unknown-native-process")
            if e.tag.startswith("system_server"):
                name = "system_server"
            layer, rule = classify_native_process(name)
            findings.append(Finding(layer, rule, e.header, i, source, name.rsplit("/", 1)[-1]))
        elif e.tag in DROPBOX_KERNEL:
            findings.extend(f for f in triage_text(e.body, source) if f.layer == Layer.KERNEL)
    return findings


def _dedupe(findings: Iterable[Finding]) -> list[Finding]:
    seen, out = set(), []
    for f in findings:
        key = (f.rule, f.process)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def triage(logs: dict[str, str]) -> TriageResult:
    """Triage several log texts at once, e.g. {'logcat': ..., 'tombstone': ..., 'dmesg': ...}."""
    findings: list[Finding] = []
    for source, text in logs.items():
        if not text:
            continue
        if "dropbox" in Path(source).name.lower():
            findings.extend(triage_dropbox(text, source))
        else:
            findings.extend(triage_text(text, source))
    # stable sort: by priority, then by the order we saw them
    findings = sorted(_dedupe(findings), key=lambda f: f.priority)
    layer = findings[0].layer if findings else Layer.UNKNOWN
    return TriageResult(layer=layer, findings=findings)


def _is_log(path: Path) -> bool:
    name = path.name.lower()
    if name.endswith(".gz"):
        name = name[:-3]
    return name.endswith((".log", ".txt"))


def read_log(path: Path) -> str:
    """Read a log file; transparently un-gzip *.gz (tradefed stores logcat as .txt.gz)."""
    path = Path(path)
    if path.suffix == ".gz":
        import gzip
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    return path.read_text(encoding="utf-8", errors="replace")


def triage_paths(paths: Iterable[Path]) -> TriageResult:
    logs = {}
    for p in paths:
        p = Path(p)
        files = sorted(x for x in p.rglob("*") if x.is_file() and _is_log(x)) if p.is_dir() else [p]
        for f in files:
            if f.name == "triage.txt":
                continue
            logs[str(f)] = read_log(f)
    return triage(logs)


def main(argv: Optional[list[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("usage: python -m framework.triage <log file or folder> [...]")
        return 2
    print(triage_paths([Path(a) for a in argv]).to_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
