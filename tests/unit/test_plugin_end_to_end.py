"""Runs a REAL inner pytest session (via pytest's own 'pytester') to prove the
plugin + pytest-rerunfailures + history + flaky report work together."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

FLAKY_TEST = '''
import os, pathlib
def test_stable():
    assert True

def test_flaky():
    # fails on the first attempt of each run, passes on the retry
    marker = pathlib.Path("attempted")
    if not marker.exists():
        marker.write_text("x")
        assert False, "first attempt fails"
    marker.unlink()

def test_broken():
    assert 1 == 2
'''


@pytest.fixture
def inner(pytester, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    pytester.makepyfile(test_inner=FLAKY_TEST)
    return pytester


def test_reruns_history_and_flaky_report(inner):
    for _ in range(2):
        result = inner.runpytest_subprocess("-p", "framework.pytest_plugin", "--reruns", "1",
                                            "--results-dir", "res")
        outcomes = result.parseoutcomes()
        # flaky: failed then passed on retry; broken: failed twice -> 2 reruns in total
        assert (outcomes["passed"], outcomes["failed"], outcomes["rerun"]) == (2, 1, 2)
    history = json.loads((inner.path / "res" / "history.json").read_text())
    assert len(history) == 2
    flaky = history[0]["tests"]["test_inner.py::test_flaky"]
    assert flaky == {"outcome": "passed", "attempts": ["failed", "passed"], "duration": flaky["duration"]}

    from framework.report import consistent_failures, flaky_tests
    assert [e.nodeid for e in flaky_tests(history)] == ["test_inner.py::test_flaky"]
    assert consistent_failures(history) == ["test_inner.py::test_broken"]


def test_slow_and_demo_tests_are_skipped_by_default(inner):
    inner.makepyfile(test_marks='''
import pytest
@pytest.mark.slow
def test_s(): pass
@pytest.mark.demo
def test_d(): pass
''')
    result = inner.runpytest_subprocess("-p", "framework.pytest_plugin", "test_marks.py", "-rs")
    result.assert_outcomes(skipped=2)
    result.stdout.fnmatch_lines(["*run with --run-slow*", "*run with --run-demo-failures*"])
