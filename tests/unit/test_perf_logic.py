import pytest

from framework import perf
from tests.unit.fakes import data


def test_parse_gfxinfo_ignores_legacy_line():
    s = perf.parse_gfxinfo(data("gfxinfo.txt"))
    assert (s.total_frames, s.janky_frames, s.janky_percent) == (412, 37, 8.98)
    assert (s.p50_ms, s.p90_ms, s.p99_ms) == (6, 13, 42)


def test_parse_gfxinfo_rejects_garbage():
    with pytest.raises(ValueError):
        perf.parse_gfxinfo("No process found for: com.android.settings")


def test_boot_median_ignores_one_outlier():
    assert perf.BootResult([30.1, 95.0, 31.0]).median == 31.0


def test_regression_limit_uses_slack_for_tiny_baselines():
    assert perf.regression_limit(100, 0.20, 5) == pytest.approx(120)  # relative wins
    assert perf.regression_limit(1.0, 0.20, 5) == pytest.approx(6.0)  # slack wins


def make_store(tmp_path, model="Pixel 6"):
    return perf.PerfStore(tmp_path / "perf.csv", "fp/build:1", model, "emulator-5554")


def test_first_sample_becomes_baseline(tmp_path):
    check = make_store(tmp_path).record_and_check("boot_time_s", 30.0, "s")
    assert check.ok and check.baseline is None and "no baseline" in check.message


def test_regression_is_caught(tmp_path):
    store = make_store(tmp_path)
    for v in (30.0, 31.0, 29.0):
        assert store.record_and_check("boot_time_s", v, "s").ok
    bad = store.record_and_check("boot_time_s", 45.0, "s", tolerance=0.20)
    assert not bad.ok and "REGRESSION" in bad.message
    assert bad.baseline == 30.0 and bad.limit == pytest.approx(36.0)


def test_failed_sample_does_not_poison_baseline(tmp_path):
    store = make_store(tmp_path)
    store.record_and_check("boot_time_s", 30.0, "s")
    store.record_and_check("boot_time_s", 90.0, "s")     # regression -> status=fail
    assert store.baseline("boot_time_s") == 30.0          # not dragged up to 60


def test_baseline_is_per_device_model(tmp_path):
    make_store(tmp_path, "Pixel 6").record_and_check("boot_time_s", 30.0, "s")
    other = make_store(tmp_path, "Ai+ Pulse")
    assert other.baseline("boot_time_s") is None          # different hardware, no comparison


def test_absolute_ceiling(tmp_path):
    check = make_store(tmp_path).record_and_check("jank", 70.0, "%", absolute_max=50)
    assert not check.ok and "OVER LIMIT" in check.message


def test_warmup_collects_samples_before_gating(tmp_path):
    store = perf.PerfStore(tmp_path / "p.csv", "fp", "Pixel", "s", min_samples=3)
    first = store.record_and_check("jank_pct", 17.0, "%", min_slack=5)
    assert first.ok and "collecting baseline: sample 1/3" in first.message
    # a lucky low first sample must not fail the normal runs that follow
    assert store.record_and_check("jank_pct", 36.0, "%", min_slack=5).ok
    assert store.record_and_check("jank_pct", 41.0, "%", min_slack=5).ok
    gated = store.record_and_check("jank_pct", 40.0, "%", min_slack=5)
    assert gated.ok and gated.baseline == 36.0            # median of 17, 36, 41
    assert not store.record_and_check("jank_pct", 60.0, "%", min_slack=5).ok
