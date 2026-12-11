"""A fake 'adb' for unit tests: no device needed.

FakeRunner replaces subprocess. It receives the command list that Adb built
(e.g. ['adb', '-s', 'emulator-5554', 'shell', 'getprop sys.boot_completed'])
and returns a canned CommandResult. Every call is recorded so tests can check
exactly which commands the framework sent.
"""
from pathlib import Path

from framework.adb import CommandResult

DATA = Path(__file__).parent / "data"


def data(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


class FakeRunner:
    def __init__(self, responses=None, default=""):
        # responses: {"shell getprop sys.boot_completed": "1" | callable | CommandResult | Exception}
        self.responses = dict(responses or {})
        self.default = default
        self.calls = []

    def __call__(self, cmd, timeout, binary=False):
        args = list(cmd[1:])
        if args[:1] == ["-s"]:
            args = args[2:]
        key = " ".join(args)
        self.calls.append(key)
        resp = self.responses.get(key, self.default)
        if callable(resp) and not isinstance(resp, CommandResult):
            resp = resp()
        if isinstance(resp, Exception):
            raise resp
        if isinstance(resp, CommandResult):
            return resp
        return CommandResult(stdout=resp, stderr="", returncode=0, stdout_bytes=resp.encode() if binary else b"")
