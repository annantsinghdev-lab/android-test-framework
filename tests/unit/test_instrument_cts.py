from framework import cts, instrument
from tests.unit.fakes import DATA, data


def test_parse_instrumentation_pass_and_fail():
    r = instrument.parse_instrumentation(data("instrumentation_raw.txt"))
    assert [(t.name, t.outcome) for t in r.tests] == [
        ("startsAtZero", "passed"), ("incrementsOnClick", "failed"), ("resetGoesBackToZero", "passed")]
    assert 'Got: view.getText() was "2"' in r.failed[0].stack   # multi-line stack kept
    assert not r.ok


def test_parse_instrumentation_process_crash():
    raw = ("INSTRUMENTATION_RESULT: shortMsg=Process crashed.\n"
           "INSTRUMENTATION_RESULT: longMsg=java.lang.NullPointerException\nINSTRUMENTATION_CODE: 0\n")
    r = instrument.parse_instrumentation(raw)
    assert r.run_error == "Process crashed." and not r.ok


def test_parse_cts_result_xml():
    r = cts.parse_result_xml(DATA / "cts_test_result.xml")
    assert (r.passed, r.failed, r.modules_done, r.modules_total) == (5, 1, 1, 1)
    assert r.fingerprint.startswith("google/sdk_gphone64")
    [f] = r.failures
    assert f.module == "CtsGestureTestCases"
    assert f.test == "android.gesture.cts.GestureTest#testGetBoundingBox"
    assert "expected:<1.0>" in f.message
    assert not r.ok
    assert "FAIL CtsGestureTestCases" in r.to_text()
