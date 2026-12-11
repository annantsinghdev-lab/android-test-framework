"""Run the Java Espresso tests of the sample app FROM the Python runner.

Install the app and its test APK first (see sample-app/README.md):
    cd sample-app && ./gradlew installDebug installDebugAndroidTest
"""
import pytest

from framework import instrument

APP_PKG = "com.annant.counter"
TEST_PKG = "com.annant.counter.test"


def test_espresso_suite(adb):
    if not instrument.is_installed(adb, TEST_PKG):
        pytest.skip(f"{TEST_PKG} not installed: cd sample-app && ./gradlew installDebug installDebugAndroidTest")
    result = instrument.run_instrumentation(adb, TEST_PKG)
    for t in result.tests:
        print(f"{t.outcome:>8}  {t.full_name}")
    assert not result.run_error, f"instrumentation run failed: {result.run_error}"
    assert result.tests, "no instrumentation tests were reported"
    assert not result.failed, "Espresso failures:\n" + "\n\n".join(
        f"{t.full_name}\n{t.stack[:1500]}" for t in result.failed)
