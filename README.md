# Android Test Automation Framework

[![CI](https://github.com/annantsinghdev-lab/android-test-framework/actions/workflows/ci.yml/badge.svg)](https://github.com/annantsinghdev-lab/android-test-framework/actions/workflows/ci.yml)

A pytest-based framework that drives Android devices and emulators over ADB. It tests system flows, triages failures to the right layer (app, framework, HAL, kernel), tracks boot time and jank per build against a baseline, flags flaky tests, and gates builds in CI.

## What it does

| Area | How |
|---|---|
| Drive devices over ADB | `framework/adb.py`: one wrapper with timeouts, clear errors, `-s <serial>` for many devices |
| System-flow UI tests | `tests/device/test_settings_ui.py` and `test_toggles_ui.py`: UI Automator via `uiautomator2` opens Settings and taps the real Wi‑Fi and Bluetooth switches, then checks the system state changed. Explicit waits only |
| Connectivity | Wi‑Fi, airplane mode and Bluetooth through `svc` / `cmd`. Bluetooth skips only if the device has no Bluetooth feature |
| Device state | Battery via `dumpsys battery`, including faking low battery or an unplugged charger |
| Logs and triage | Every test saves logcat. On failure: logcat, `dumpsys activity`, `dumpsys dropbox` (crash archive, works without root), tombstones, dmesg and a screenshot, then `framework/triage.py` labels the layer (app / framework / HAL / kernel / SELinux) |
| Crash check | A test fails if an app crashes (`FATAL EXCEPTION`) or ANRs while it runs, even if its assertions passed |
| Performance | Jank from `dumpsys gfxinfo` **and** from a Perfetto trace (SurfaceFlinger frame timeline, `framework/trace_analysis.py`), boot time (median of 3 reboots) plus a Perfetto **boot trace** split into phases (zygote → system_server → SystemUI → launcher). After 3 warm-up samples, each value is compared to a baseline (20% regression gate) |
| Flaky tests | `--reruns 1`, plus `results/history.json` and a flaky report across runs |
| Espresso (Java) | `sample-app/`: counter app with 3 Espresso tests and JaCoCo. Python runs them via `am instrument` |
| CTS | `framework/cts.py` runs a module with `cts-tradefed`, parses `test_result.xml` and triages every failure to a layer from its stack trace and the tradefed device logs |
| CI gate | `.github/workflows/ci.yml`: unit job, then an emulator job that fails on regressions |
| git bisect | `scripts/bisect_demo.py` finds the bad commit out of 20 automatically |

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python scripts/fetch_test_traces.py   # once: 2 public Perfetto sample traces for the unit tests
pytest tests/unit -v               # no device needed: 92 tests of the framework logic

# start an emulator (Android Studio > Device Manager > ▶), then:
python -m framework devices        # should list emulator-5554  device
pytest tests/device -v --reruns 1  # the device suite
```

More commands:

```bash
pytest tests/device -v --run-slow                          # + boot-time test (reboots 3x)
pytest tests/device/test_demo_failures.py --run-demo-failures   # see logs + triage on purpose
python -m framework loop --runs 5                          # 5 runs, then flaky report
python -m framework report                                 # flaky report from history
python -m framework triage results/failures/<test-folder>  # triage any saved logs
python -m framework all-devices                            # every connected device in parallel
python -m framework perfetto trace.perfetto-trace          # 10 s system trace -> ui.perfetto.dev
python -m framework.trace_analysis frames trace.perfetto-trace com.android.settings   # jank from a trace
python -m framework.trace_analysis boot results/traces/boot.perfetto-trace com.google.android.apps.nexuslauncher   # boot phases
pytest tests/device -v -k "toggle or perfetto"             # UI Automator toggles + Perfetto jank
python -m framework.cts triage ~/android-cts               # per-failure layer triage of the last CTS run
pytest tests/unit --cov=framework --cov-report=term-missing   # framework code coverage
python scripts/bisect_demo.py                              # git bisect demo
```

## Architecture

```
android-test-framework/
├── framework/                 # the reusable library
│   ├── adb.py                 # ADB wrapper: run, shell, timeouts, wait_for_boot, reboot timing
│   ├── waits.py               # wait_until(): poll instead of sleep
│   ├── device.py              # build info, prepare device, focused app / launcher
│   ├── connectivity.py        # Wi-Fi / airplane / Bluetooth state + toggles
│   ├── battery.py             # dumpsys battery parse + fake state
│   ├── triage.py              # log signatures -> app / framework / HAL / kernel / SELinux
│   ├── perf.py                # gfxinfo jank, boot time, Perfetto capture + boot trace, regression gate
│   ├── trace_analysis.py      # Perfetto trace -> jank % (frame timeline) and boot phases (SQL)
│   ├── ui_settings.py         # UI Automator: find and tap Settings switches
│   ├── report.py              # run history + flaky-test report
│   ├── instrument.py          # run + parse Espresso / am instrument
│   ├── cts.py                 # run cts-tradefed, parse test_result.xml, triage failures
│   ├── pytest_plugin.py       # options, result recording, triage/perf summaries
│   └── __main__.py            # `python -m framework ...` CLI
├── tests/
│   ├── unit/                  # offline tests with a fake adb (run anywhere, run in CI first)
│   └── device/                # tests against a real device / emulator
├── sample-app/                # Java app + Espresso + JaCoCo (Level 2)
├── scripts/                   # CI device script, git bisect demo, sample-trace fetcher
├── .github/workflows/ci.yml   # regression gate
└── results/                   # created at run time, git-ignored (logs can hold personal data)
```

## Test results

From a GitHub Actions run on an Android 14 (API 34) emulator:

| Suite | Result |
|---|---|
| Unit tests (fake adb and 2 public Perfetto traces) | 92 passed, 78% coverage of `framework/` |
| Device tests on the emulator | 21 passed, 4 skipped, 0 flaky |

The device run covers smoke checks, battery, Wi-Fi, airplane mode and Bluetooth, the Settings switches through UI Automator, jank from both `gfxinfo` and Perfetto, and the Espresso suite. The 4 skipped tests are opt-in: three deliberate failures that demonstrate triage, and the boot-time test, which reboots the device.

```
tests/device/test_connectivity.py::test_wifi_toggle PASSED
tests/device/test_connectivity.py::test_airplane_mode_toggle PASSED
tests/device/test_instrumentation.py::test_espresso_suite PASSED
tests/device/test_perf.py::test_perfetto_jank_during_scroll PASSED
tests/device/test_toggles_ui.py::test_wifi_toggle_via_settings_ui PASSED
tests/device/test_toggles_ui.py::test_bluetooth_toggle_via_settings_ui PASSED
...
21 passed, 4 skipped in 95.21s
No flaky tests detected.
```

## Limitations

- Jank on a CI emulator is high because it renders in software. Compare builds with each other, not with a real phone.
- The CTS runner and result triage are unit-tested on sample results, but no full CTS module has been run yet, because it needs a separate download of about 1 GB.
- Boot-time measurement is not part of CI. Run it with `--run-slow`.
