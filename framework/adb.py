"""ADB wrapper: the single place where this framework talks to a device.

Every other module calls ``Adb.run`` / ``Adb.shell`` instead of calling
``subprocess`` directly. That gives us one place to add:

* a timeout on every command (a hung device must never hang the test run),
* clear errors that show the exact command, exit code, stdout and stderr,
* device selection with ``-s <serial>`` so several devices can be driven,
* a swappable "runner" so unit tests can fake the device (see tests/unit).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from framework.waits import wait_until

DEFAULT_TIMEOUT = 30  # seconds


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class AdbError(RuntimeError):
    """An adb command exited with a non-zero code."""

    def __init__(self, cmd: list[str], returncode: int, stdout: str = "", stderr: str = ""):
        self.cmd = cmd
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(
            f"adb command failed (exit {returncode}): {' '.join(cmd)}\n"
            f"  stderr: {stderr.strip()[:500]}\n"
            f"  stdout: {stdout.strip()[:500]}"
        )


class AdbTimeout(AdbError):
    """An adb command did not finish within its timeout."""

    def __init__(self, cmd: list[str], timeout: float):
        self.timeout = timeout
        RuntimeError.__init__(self, f"adb command timed out after {timeout}s: {' '.join(cmd)}")
        self.cmd, self.returncode, self.stdout, self.stderr = cmd, -1, "", ""


class AdbNotFound(RuntimeError):
    """The adb binary is not installed / not on PATH."""


# --------------------------------------------------------------------------- #
# Runner: the function that actually executes a process.
# Production uses subprocess; unit tests pass a fake.
# --------------------------------------------------------------------------- #
@dataclass
class CommandResult:
    stdout: str
    stderr: str
    returncode: int
    stdout_bytes: bytes = field(default=b"", repr=False)


Runner = Callable[[list, float, bool], CommandResult]


def subprocess_runner(cmd: list[str], timeout: float, binary: bool = False) -> CommandResult:
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AdbTimeout(cmd, timeout) from exc
    except FileNotFoundError as exc:
        raise AdbNotFound(
            f"Could not run '{cmd[0]}'. Install Android SDK platform-tools and put adb on "
            "your PATH, or set the ADB environment variable to the full path of adb."
        ) from exc
    out_b = proc.stdout or b""
    return CommandResult(
        stdout="" if binary else out_b.decode("utf-8", errors="replace"),
        stderr=(proc.stderr or b"").decode("utf-8", errors="replace"),
        returncode=proc.returncode,
        stdout_bytes=out_b if binary else b"",
    )


def find_adb() -> str:
    """Locate adb: $ADB, then PATH, then $ANDROID_HOME/platform-tools."""
    if os.environ.get("ADB"):
        return os.environ["ADB"]
    found = shutil.which("adb")
    if found:
        return found
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        root = os.environ.get(var)
        if root:
            for name in ("adb", "adb.exe"):
                candidate = os.path.join(root, "platform-tools", name)
                if os.path.exists(candidate):
                    return candidate
    return "adb"  # let the runner raise AdbNotFound with a helpful message


# --------------------------------------------------------------------------- #
# Device discovery
# --------------------------------------------------------------------------- #
@dataclass
class DeviceEntry:
    serial: str
    state: str  # "device", "offline", "unauthorized", ...
    details: dict = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return self.state == "device"


def parse_devices(output: str) -> list[DeviceEntry]:
    """Parse the output of ``adb devices -l``.

    Example input::

        List of devices attached
        emulator-5554          device product:sdk_gphone64 model:sdk_gphone64 transport_id:1
        R58M12345AB            unauthorized usb:1-1 transport_id:2
    """
    devices = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        details = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        devices.append(DeviceEntry(serial=parts[0], state=parts[1], details=details))
    return devices


def list_devices(runner: Optional[Runner] = None, adb_path: Optional[str] = None) -> list[DeviceEntry]:
    runner = runner or subprocess_runner
    cmd = [adb_path or find_adb(), "devices", "-l"]
    result = runner(cmd, DEFAULT_TIMEOUT, False)
    if result.returncode != 0:
        raise AdbError(cmd, result.returncode, result.stdout, result.stderr)
    return parse_devices(result.stdout)


# --------------------------------------------------------------------------- #
# The wrapper itself
# --------------------------------------------------------------------------- #
class Adb:
    """Talk to ONE device. Create one Adb object per device serial."""

    def __init__(self, serial: Optional[str] = None, runner: Optional[Runner] = None,
                 adb_path: Optional[str] = None):
        self.serial = serial
        self.runner = runner or subprocess_runner
        self.adb_path = adb_path or find_adb()

    # -- low level ---------------------------------------------------------- #
    def _cmd(self, args) -> list[str]:
        cmd = [self.adb_path]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd + [str(a) for a in args]

    def run(self, *args, timeout: float = DEFAULT_TIMEOUT, check: bool = True) -> str:
        """Run ``adb [-s serial] <args...>`` and return stdout (stripped)."""
        cmd = self._cmd(args)
        result = self.runner(cmd, timeout, False)
        if check and result.returncode != 0:
            raise AdbError(cmd, result.returncode, result.stdout, result.stderr)
        return result.stdout.strip()

    def run_binary(self, *args, timeout: float = DEFAULT_TIMEOUT) -> bytes:
        """Run an adb command whose output is binary (e.g. ``exec-out screencap -p``)."""
        cmd = self._cmd(args)
        result = self.runner(cmd, timeout, True)
        if result.returncode != 0:
            raise AdbError(cmd, result.returncode, "", result.stderr)
        return result.stdout_bytes

    def shell(self, command: str, timeout: float = DEFAULT_TIMEOUT, check: bool = True) -> str:
        """Run a command in the device's shell: ``adb shell "<command>"``.

        Since Android 7 adb returns the remote exit code, so ``check=True``
        catches commands that fail on the device too.
        """
        return self.run("shell", command, timeout=timeout, check=check)

    # -- convenience -------------------------------------------------------- #
    def getprop(self, name: str) -> str:
        return self.shell(f"getprop {name}")

    def get_state(self) -> str:
        """'device' when reachable; raises AdbError when offline / missing."""
        return self.run("get-state", timeout=10)

    def is_booted(self) -> bool:
        """True once Android reports boot completed. Never raises."""
        try:
            return self.getprop("sys.boot_completed") == "1"
        except (AdbError, AdbTimeout):
            return False

    def wait_for_boot(self, timeout: float = 180, interval: float = 1.0) -> float:
        """Block until ``sys.boot_completed == 1``. Returns seconds waited.

        Step 1: ``adb wait-for-device`` - the adb transport is up (kernel +
                adbd running). Android itself may still be starting.
        Step 2: poll the property until the framework says boot is complete.
        """
        start = time.monotonic()
        try:
            self.run("wait-for-device", timeout=timeout)
        except AdbTimeout as exc:
            raise TimeoutError(f"device {self.serial} did not appear within {timeout}s") from exc
        remaining = max(1.0, timeout - (time.monotonic() - start))
        wait_until(self.is_booted, timeout=remaining, interval=interval,
                   message=f"sys.boot_completed never became 1 on {self.serial}")
        return time.monotonic() - start

    def reboot_and_measure(self, timeout: float = 300) -> float:
        """Reboot and return seconds from the reboot command to boot completed.

        Subtle bug avoided here: right after ``adb reboot`` returns, the device
        can STILL report ``sys.boot_completed=1`` for a moment (it has not gone
        down yet). If we started polling immediately we could measure ~0 s.
        So we first wait until the device is really down / not booted.
        """
        start = time.monotonic()
        self.run("reboot", timeout=60)
        wait_until(lambda: not self.is_booted(), timeout=60, interval=0.2,
                   message="device did not go down after 'adb reboot'")
        remaining = max(1.0, timeout - (time.monotonic() - start))
        self.wait_for_boot(timeout=remaining, interval=0.5)
        return time.monotonic() - start

    def logcat_clear(self) -> bool:
        """Clear the log buffers. Some devices refuse for some buffers -> False."""
        try:
            self.run("logcat", "-c", timeout=15)
            return True
        except AdbError:
            return False

    def logcat_dump(self, *extra: str, timeout: float = 60) -> str:
        """Dump (``-d``) the current log and return it. ``threadtime`` adds pid/tid/time."""
        return self.run("logcat", "-d", "-v", "threadtime", *extra, timeout=timeout, check=False)

    def screenshot(self, path) -> None:
        png = self.run_binary("exec-out", "screencap", "-p", timeout=30)
        with open(path, "wb") as fh:
            fh.write(png)

    def pull(self, remote: str, local: str, timeout: float = 120) -> str:
        return self.run("pull", remote, local, timeout=timeout)

    def push(self, local: str, remote: str, timeout: float = 120) -> str:
        return self.run("push", local, remote, timeout=timeout)

    def __repr__(self) -> str:
        return f"Adb(serial={self.serial!r})"
