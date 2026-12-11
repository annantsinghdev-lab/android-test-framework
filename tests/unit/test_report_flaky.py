from framework.report import RunRecorder, consistent_failures, flaky_tests, format_report, load_history


def run(build, **tests):
    return {"run_id": "r", "build": build, "tests": {
        n: {"outcome": o, "attempts": a} for n, (o, a) in tests.items()}}


def test_recorder_tracks_rerun_then_pass(tmp_path):
    rec = RunRecorder(tmp_path / "h.json", build="b1")
    rec.record("t::a", "setup", "passed")
    rec.record("t::a", "call", "rerun")      # pytest-rerunfailures: failed, will retry
    rec.record("t::a", "setup", "passed")
    rec.record("t::a", "call", "passed")
    rec.record("t::a", "teardown", "passed")
    assert rec.tests["t::a"]["outcome"] == "passed"
    assert rec.tests["t::a"]["attempts"] == ["failed", "passed"]


def test_recorder_teardown_failure_becomes_error(tmp_path):
    rec = RunRecorder(tmp_path / "h.json")
    rec.record("t::crash", "setup", "passed")
    rec.record("t::crash", "call", "passed")
    rec.record("t::crash", "teardown", "failed")   # crash check fired after the body passed
    assert rec.tests["t::crash"]["outcome"] == "error"


def test_recorder_skip(tmp_path):
    rec = RunRecorder(tmp_path / "h.json")
    rec.record("t::s", "setup", "skipped")
    assert rec.tests["t::s"]["outcome"] == "skipped"


def test_save_appends_runs(tmp_path):
    for _ in range(2):
        rec = RunRecorder(tmp_path / "h.json", build="b1")
        rec.record("t::a", "call", "passed")
        rec.save()
    assert len(load_history(tmp_path / "h.json")) == 2


def test_flaky_within_one_run_via_retry():
    history = [run("b1", **{"t::a": ("passed", ["failed", "passed"])})]
    [e] = flaky_tests(history)
    assert e.nodeid == "t::a" and e.recovered_by_retry == 1


def test_flaky_across_runs_same_build():
    history = [run("b1", **{"t::a": ("passed", ["passed"])}),
               run("b1", **{"t::a": ("failed", ["failed", "failed"])})]
    [e] = flaky_tests(history)
    assert (e.passes, e.fails) == (1, 1)


def test_different_builds_are_not_flaky_but_a_regression():
    # passed on build 1, fails on build 2 every time -> REGRESSION, not flaky
    history = [run("b1", **{"t::a": ("passed", ["passed"])}),
               run("b2", **{"t::a": ("failed", ["failed"])}),
               run("b2", **{"t::a": ("failed", ["failed"])})]
    assert flaky_tests(history) == []
    assert consistent_failures(history, build="b2") == ["t::a"]


def test_format_report():
    history = [run("b1", **{"t::flaky": ("passed", ["failed", "passed"]), "t::ok": ("passed", ["passed"])})]
    text = format_report(history)
    assert "FLAKY TESTS" in text and "t::flaky" in text and "t::ok" not in text.split("FLAKY TESTS")[1]
