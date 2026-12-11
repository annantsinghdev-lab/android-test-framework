"""Explicit waits: poll a condition instead of sleeping a fixed time.

``time.sleep(5)`` is the #1 cause of flaky device tests: on a fast device you
waste time, on a slow device 5 s is not enough and the test fails randomly.
``wait_until`` checks often and returns the moment the condition is true.
"""
from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")


def wait_until(condition: Callable[[], T], timeout: float = 30, interval: float = 0.5,
               message: str = "condition not met") -> T:
    """Call ``condition()`` until it returns something truthy; return that value.

    Raises ``TimeoutError`` (with ``message``) if ``timeout`` seconds pass.
    Exceptions raised by ``condition`` propagate, so pass a condition that
    handles "device not ready yet" itself (see ``Adb.is_booted``).
    """
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{message} (waited {timeout:.0f}s)")
        time.sleep(interval)
