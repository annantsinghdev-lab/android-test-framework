# Android Test Automation Framework: The Complete Guide

*A from-scratch explanation of every concept, every file and every decision in this project.*

---

## How to read this guide

This guide assumes you know basic Python and nothing else. It is written in the order you need it:

| Part | What you learn | Read it when |
|---|---|---|
| 1. The big picture | What the project is and why a company like Ai+ needs it | First |
| 2. Background theory | Android's layers, ADB, logs, testing theory, every tool used | Before you read any code |
| 3. Architecture | How the pieces fit and what happens during one test run | Before the code walkthrough |
| 4. Step-by-step build | Every file, in the order it was built, with the reasoning | With the code open next to it |
| 5. Running it | Setup on Windows/macOS/Linux, every command, reading the output | When you run it |
| 6. Troubleshooting | What goes wrong and how to fix it | When something breaks |
| 7. Interview preparation | Pitch, deep-dive Q&A, honest status, mapping to the job description | The night before |
| 8. Glossary | Every term in one place | Any time |

Tip: read Part 2 slowly. Once the theory is clear, the code is mostly obvious.

---

# Part 1: The big picture

## 1.1 What the project is, in one sentence

> "A pytest-based framework that drives Android devices over ADB, tests system flows, triages failures to the right layer, tracks boot time and jank per build, and gates builds in CI."

## 1.2 The problem it solves

A phone maker such as Ai+ builds its own operating system (NxtQuantum OS) on top of Android. Every month there is a new build: security patches, new features, driver updates. Before a build reaches customers someone must answer four questions:

1. **Does it still work?** Does it boot, do Settings, Wi‑Fi, Bluetooth and battery reporting behave?
2. **If something broke, where?** Is it the app, the Android framework, a vendor driver (HAL) or the Linux kernel? Each is owned by a different team, so this decides who fixes the bug.
3. **Did it get slower?** Boot time and smoothness (jank) must not regress.
4. **Can we trust the result?** A test that fails randomly ("flaky") wastes everyone's time and hides real bugs.

Doing this by hand for every build on every phone model is slow and error-prone. This project automates it. That is exactly the job description: *"building the automation that tests NxtQuantum OS at the framework, HAL and device level and the tooling that catches regressions before users do."*

## 1.3 What it looks like when it runs

You plug in a phone or start an emulator and type `pytest tests/device -v --reruns 1`. The framework then:

1. finds the device, waits until Android has fully booted, and records exactly which build it is (the *fingerprint*);
2. makes the device predictable: animations off, screen on, unlocked;
3. runs about 20 tests: smoke checks, Settings navigation through the real UI, Wi‑Fi/airplane toggles, battery checks, a jank measurement and a Perfetto trace;
4. saves the device log for every test. When a test fails it also collects evidence (logs, system state, crash dumps, a screenshot) and prints its best guess of which layer failed, with the exact log line as evidence;
5. retries failed tests once. A test that fails and then passes is reported as **flaky**, not as a product bug;
6. stores every result in a history file and every performance number in a CSV, so the next build is compared against this one.

In CI (GitHub Actions) the same thing runs on a cloud emulator for every code change, and the change is blocked if anything regresses.

## 1.4 Level 1 and Level 2

The original spec splits the work into two levels:

- **Level 1 (core)**: ADB wrapper, fixtures, smoke/UI/connectivity/battery tests, triage, jank and boot time, flaky detection. All of it is in this repository.
- **Level 2 (extensions)**: Espresso tests in Java, JaCoCo coverage, Perfetto, CTS, the GitHub Actions gate and git bisect. All of the code is in this repository too. Some of it can only be *proven* on a machine with the Android SDK, the CTS download or GitHub (see Part 7.4 for the honest status).

---

# Part 2: Background theory (from zero)

## 2.1 What Android is: the layer cake

Android is not one program. It is a stack of layers, and each layer only talks to the layers next to it.

```
┌──────────────────────────────────────────────────────────────┐
│  APPS            Settings, Camera, your app (Java/Kotlin)     │  each app = its own Linux process
├──────────────────────────────────────────────────────────────┤
│  FRAMEWORK       system_server: ActivityManager, WindowManager│  Java, one big process
│                  PackageManager, PowerManager ...             │
│                  + native daemons: surfaceflinger, zygote ... │  C++
├──────────────────────────────────────────────────────────────┤
│  HAL             Hardware Abstraction Layer: camera, audio,   │  vendor processes named
│                  sensors, Wi-Fi, vibrator, lights ...         │  android.hardware.* / vendor.*
├──────────────────────────────────────────────────────────────┤
│  KERNEL          Linux kernel + device drivers                │  the core of the OS
└──────────────────────────────────────────────────────────────┘
                          HARDWARE
```

Here is each layer in plain words.

**Apps.** Every app, including system apps such as Settings, runs in its own Linux process with its own user ID. An app crash kills only that app.

**Framework.** The "brain" of Android is one process called **`system_server`**. Inside it run dozens of *system services*: `ActivityManager` (starts apps, detects hangs), `WindowManager` (which window is on top), `PackageManager` (installed apps), `PowerManager` and others. Apps talk to these services through **Binder**, Android's inter-process communication mechanism. Next to `system_server` there are native (C++) daemons such as `surfaceflinger` (draws everything on screen) and `zygote` (the template process every app is forked from). **If `system_server` crashes, the whole Android userspace restarts.** The screen goes black and the boot animation comes back.

**HAL (Hardware Abstraction Layer).** The framework does not talk to a camera chip directly. It talks to a standard interface (for example "camera provider version 2.4") that the phone vendor implements for their specific hardware. Since Android 8 ("Project Treble") these implementations run as **separate processes**, usually named `android.hardware.<thing>...` or `vendor.<company>...` and stored under `/vendor/bin/hw/`. This separation lets Google update the framework without rewriting every vendor's drivers. A HAL crash usually breaks one feature (for example the camera) and the HAL restarts.

**Kernel.** The Linux kernel manages memory, processes, files and the real device drivers. A serious kernel bug causes a **kernel panic**: the whole phone reboots.

**Why this matters for testing.** The job description says: *"OS and Android-stack understanding sufficient to localise a failure to app, framework, HAL or kernel."* Each layer is owned by a different team, so the first question about any failure is *where* it happened. Part 2.3 shows how each layer's failure looks in the logs.

**Two more terms you will meet:**

- **SELinux** is a security system in the kernel that decides which process may touch which file or service. When it blocks something it logs an `avc: denied` line. A missing SELinux permission is a very common cause of "works on the engineer's build, fails on the user build."
- **Build fingerprint** is a unique string that identifies an exact OS build, for example `google/sdk_gphone64_x86_64/emu64xa:14/UE1A.230829.036/10840234:userdebug/dev-keys`. The format is `brand/product/device:android-version/build-id/build-number:build-type/keys`. Every test report must say which fingerprint was tested, otherwise the result means nothing.
- **Build types:** `user` is what customers get (locked down). `userdebug` is like user but allows root for debugging. `eng` is the developer build. Emulators are usually `userdebug`.

## 2.2 ADB: the cable between your computer and the phone

**ADB (Android Debug Bridge)** is the command-line tool that lets a computer control an Android device. It has three parts:

```
 your computer                                          the device
┌──────────────┐   ┌────────────────────┐   USB or   ┌──────────────┐
│ adb (client) │──▶│ adb server         │── TCP ────▶│ adbd (daemon)│──▶ runs commands
│ "adb shell"  │   │ background process │            │ on the phone │
└──────────────┘   │ port 5037          │            └──────────────┘
                   └────────────────────┘
```

- The **client** is the `adb` command you type.
- The **server** starts automatically in the background on your computer and keeps track of all connected devices.
- **`adbd`** is the daemon running on the device that executes what you ask.

Every device has a **serial**. A real phone has something like `R58M12345AB`. The first emulator is `emulator-5554` (5554 is its console port). With more than one device connected you must choose with `adb -s <serial> ...`.

`adb devices` lists them, with a state:

| State | Meaning |
|---|---|
| `device` | connected and ready |
| `unauthorized` | the phone is asking "Allow USB debugging?". Tap Allow on the phone |
| `offline` | connected but not responding (still booting, or a bad cable) |

### The ADB commands this project uses

| Command | What it does | Used in |
|---|---|---|
| `adb devices -l` | list devices with details | finding the device |
| `adb wait-for-device` | block until the device is connected | boot wait |
| `adb shell <cmd>` | run a command in the device's Linux shell | everywhere |
| `adb reboot` | restart the device | boot-time test |
| `adb logcat -d` / `-c` | dump / clear the device log | every test |
| `adb exec-out screencap -p` | take a PNG screenshot (binary-safe) | failure evidence |
| `adb pull` / `adb push` | copy files from / to the device | Perfetto trace |
| `adb root` | restart adbd as root (only on userdebug/eng builds) | HAL crash demo |

### Commands you run *inside* `adb shell`

| Command | What it does | Example |
|---|---|---|
| `getprop <name>` | read a system property. Properties are key/value settings of the OS | `getprop sys.boot_completed` → `1` |
| `settings get/put global <key>` | read/write a system setting | `settings put global window_animation_scale 0` |
| `dumpsys <service>` | ask a system service to print its internal state | `dumpsys battery`, `dumpsys window`, `dumpsys gfxinfo <pkg>` |
| `am start -W -a <action>` | Activity Manager: launch a screen (`-W` waits until it is shown) | `am start -W -a android.settings.SETTINGS` |
| `am crash <pkg>` | make an app crash on purpose | demo test |
| `am instrument -w -r ...` | run on-device instrumentation (Espresso) tests | Espresso bridge |
| `pm list packages / features` | Package Manager: installed apps / hardware features | Bluetooth feature check |
| `input keyevent <code>` | simulate a key press: 3 = HOME, 4 = BACK, 82 = MENU | home test, unlock |
| `svc wifi enable/disable` | turn Wi‑Fi on/off | Wi‑Fi test |
| `cmd <service> ...` | modern service commands (Android 11+) | `cmd wifi status`, `cmd connectivity airplane-mode enable` |
| `service list` | list registered Binder system services | smoke test |
| `pidof <process>` | process ID of a running process | `pidof system_server` |
| `perfetto ...` | record a system trace | perf |

**Key property for this project:** `sys.boot_completed` becomes `1` when Android has finished booting. ADB can connect long before that (as soon as the kernel and `adbd` are up), so "ADB is connected" does **not** mean "Android is ready". This distinction is in `Adb.wait_for_boot`.

## 2.3 Where Android writes evidence: logs and dumps

When something goes wrong you need evidence. Android leaves it in five places.

### logcat: the main log

Every process writes log lines to a shared in-memory ring buffer. `adb logcat` reads it. With `-v threadtime` each line looks like:

```
12-11 10:15:02.452  4242  4242 E AndroidRuntime: FATAL EXCEPTION: main
 date   time         PID   TID  │ tag             message
                                level: V(erbose) D(ebug) I(nfo) W(arn) E(rror) F(atal)
```

There are several buffers: `main` (apps), `system` (framework), `crash` (crashes), `events` (structured system events), `radio`, and sometimes `kernel`. A plain `logcat -d` prints main + system + crash, which is what we need. `-d` means *dump what is there and exit* (otherwise logcat keeps streaming forever). `-c` clears the buffers.

Because the buffer is a ring (old lines are overwritten), the framework **clears it before each test and saves it after**, so each test gets exactly its own log.

### The failure signatures of each layer

These are the patterns `framework/triage.py` searches for. Learning them is the "Android-stack understanding" the job asks for.

**App crash (Java/Kotlin exception nobody caught):**
```
E AndroidRuntime: FATAL EXCEPTION: main
E AndroidRuntime: Process: com.example.notes, PID: 4242
E AndroidRuntime: java.lang.NullPointerException: ...
E AndroidRuntime:     at com.example.notes.NotesActivity.onCreate(NotesActivity.java:42)
```
→ layer **APP**. The `Process:` line names the app.

**ANR, "Application Not Responding":** the app's main thread was blocked too long. Input not handled within about 5 s, a foreground broadcast not finished within about 10 s, a service not responding within about 20 s.
```
E ActivityManager: ANR in com.example.gallery (com.example.gallery/.MainActivity)
E ActivityManager: Reason: Input dispatching timed out ...
```
→ layer **APP** (main thread blocked), or occasionally a slow system service it was waiting on. Stack traces of all threads are written to `/data/anr/`.

**Framework crash, a crash inside `system_server`:**
```
E AndroidRuntime: *** FATAL EXCEPTION IN SYSTEM PROCESS: android.display
E Zygote  : Exit zygote because system server (pid 1532) has died
```
→ layer **FRAMEWORK**. There is also the system **Watchdog**: a thread inside system_server checks that key services respond. If one is stuck for about a minute it logs `*** WATCHDOG KILLING SYSTEM PROCESS` and restarts Android.

**Native crash (C/C++ code died from a signal such as SIGSEGV, a bad memory access, or SIGABRT, an abort):**
```
F libc    : Fatal signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0 in tid 830 (HwBinder:812_1),
            pid 812 (android.hardware.camera.provider@2.4-service_64)
F DEBUG   : pid: 812, tid: 830, name: HwBinder:812_1  >>> /vendor/bin/hw/android.hardware.camera.provider@2.4-service_64 <<<
```
The system then writes a **tombstone** (a crash report with registers, stack and memory maps) to `/data/tombstones/tombstone_NN`. The **process name decides the layer**:

| Process that crashed | Layer |
|---|---|
| `android.hardware.*`, `vendor.*`, anything in `/vendor/` | **HAL** |
| `system_server`, `surfaceflinger`, `zygote`, `servicemanager`, `/system/bin/*` | **FRAMEWORK** (native part) |
| an app package such as `com.game.app` | **APP** (the app's native code) |

**Kernel problem:**
```
Unable to handle kernel NULL pointer dereference at virtual address 0000000000000008
Internal error: Oops: 96000005 [#1] PREEMPT SMP
Kernel panic - not syncing: Fatal exception
```
→ layer **KERNEL**. These appear in the kernel log (`dmesg`, readable only with root) or, after the reboot, in `/sys/fs/pstore/` or the `last_kmsg`.

**SELinux denial:**
```
avc: denied { read } for comm="sensors@2.0-ser" name="iio:device0" scontext=u:r:hal_sensors_default:s0
     tcontext=u:object_r:sysfs:s0 tclass=dir permissive=0
```
→ **SELINUX policy**. `scontext` is *who* was denied (here, the sensors HAL), `tcontext` is *what* it tried to touch. `permissive=0` means it was really blocked.

### The other evidence sources

| Source | Command | What it gives you |
|---|---|---|
| dumpsys | `adb shell dumpsys activity` | the state of activities, processes and recent crashes at that moment |
| tombstones | `/data/tombstones/` | full native crash reports (needs root to read) |
| ANR traces | `/data/anr/` | stack of every thread at the moment of the ANR |
| dmesg | `adb shell dmesg` | the kernel log (needs root) |
| bugreport | `adb bugreport` | a huge zip of everything (slow, 1–2 minutes). The framework collects a "bugreport-lite" instead |

### Root-cause ordering

When several signatures appear together, the **deepest layer is usually the cause and the higher ones are symptoms.** Example: the camera HAL crashes (SIGSEGV), then the camera app crashes because it lost its camera. The app crash is real, but fixing the app would not help. So triage ranks KERNEL > HAL > FRAMEWORK > APP crash > ANR > SELinux, and reports the deepest one as the most likely root cause, while still listing all findings.

## 2.4 Testing theory you must know

### The levels of testing

| Level | Tests what | Example in this project | Speed |
|---|---|---|---|
| **Unit test** | one function or class in isolation, with fakes for everything around it | `tests/unit/test_triage.py`, `CounterTest.java` | milliseconds |
| **Integration test** | several real components working together | `test_plugin_end_to_end.py` (pytest + plugin + rerun plugin + history) | seconds |
| **System test** | the whole product on real hardware, from the outside | `tests/device/*` against an emulator or phone | seconds to minutes |

The **test pyramid** says to have many fast unit tests at the bottom, fewer integration tests, and the fewest slow system tests at the top. Unit tests find logic bugs in seconds. System tests find "does it really work on the device" bugs. This project has both, and CI runs the unit tests first so a silly mistake fails in 30 seconds instead of after a 10-minute emulator boot.

**Black-box vs white-box.** A black-box test only uses the outside interface (tap the screen, read the result). A white-box test uses knowledge of the code inside (for example calling `Counter.increment()` directly, or reading `dumpsys` internals). The device tests are mostly black-box. The unit tests are white-box.

### Flaky tests

A **flaky test** sometimes passes and sometimes fails **with no change to the code or the build**. Flakiness is the biggest practical problem in device testing. Common causes:

| Cause | Fix used in this project |
|---|---|
| Fixed sleeps (`sleep(2)`) that are too short on a slow device | `wait_until()` polls until a condition is true |
| Animations make elements move or appear late | animations disabled for the whole session |
| Leftover state from the previous test (Wi‑Fi left off) | every test restores what it changed, in a teardown |
| Text differs between Android versions | case-insensitive regex such as `wi.?fi` |
| The device itself is slow or busy | retry once and *report* the test as flaky |

**Retries are a diagnostic, not a cure.** `pytest --reruns 1` re-runs a failed test once. If it then passes, the build is not blocked, but the test is **recorded as flaky** so someone fixes it. Retrying silently without recording is a bad practice: it hides real intermittent bugs.

How the project defines flaky: *on the same build, the test both passed and failed*, either inside one run (failed, then passed on retry) or across runs. If a test passes on build A and fails every time on build B, that is **not** flaky. That is a **regression**, and `report.py` lists it separately as a "consistent failure".

### Coverage

**Code coverage** measures which lines (and branches: both sides of each `if`) of the code were executed by the tests. 72% line coverage means 28% of lines never ran during testing, so bugs there cannot be caught.

Two kinds appear in this project, and you must not confuse them:

- **Python framework coverage** (`coverage.py` / `pytest-cov`) says how much of *our test framework* the unit tests exercise. It says nothing about Android.
- **App coverage** (**JaCoCo**, in the sample app) says how much of *the app's Java code* the Espresso tests executed.

Coverage shows what is *not* tested. High coverage does not prove the tests are good: a test can run a line without checking its result.

### Regression, baseline, and regression gate

- A **regression** is something that used to work (or was fast) and now does not (or is slow).
- A **baseline** is the reference value you compare against: the median of the last few good measurements.
- A **regression gate** is an automatic check that blocks a build if it is worse than the baseline by more than a tolerance (20% here). It turns a number into a yes/no decision a pipeline can act on.

### Why the median, not the average

Boot time varies: a background update or a disk hiccup can make one boot slow. Take three boots of 30, 31 and 95 seconds. The average is 52 s, which looks like a huge regression. The **median** (the middle value when sorted) is 31 s. The median ignores one outlier. That is why the boot test reboots three times and reports the median.

## 2.5 The tools, one by one

### Python and pytest

**pytest** is the most popular Python test runner. The concepts you need:

**Test discovery:** pytest finds files named `test_*.py` and runs functions named `test_*`.

**Assertions:** a plain `assert x == y`. If it is false, the test fails and pytest shows both values.

**Fixtures:** functions that prepare something a test needs. A test asks for a fixture by naming it as a parameter:
```python
@pytest.fixture
def adb(device_session):          # fixtures can use other fixtures
    return device_session.adb

def test_boot_completed(adb):     # pytest sees "adb", runs the fixture, passes the result
    assert adb.getprop("sys.boot_completed") == "1"
```
- **`yield` fixtures:** code before `yield` is setup and code after is teardown. Teardown runs even if the test failed, which is how we always restore Wi‑Fi or reset the fake battery.
- **Scope:** `scope="session"` means create once for the whole run (connecting to the device). The default `function` scope means once per test (clearing logcat).
- **`autouse=True`:** the fixture runs for every test without being named (log capture).

**Markers:** labels on tests, such as `@pytest.mark.slow`, used to select or skip them (`-m "not ui"`).

**Parametrize:** `@pytest.mark.parametrize` runs one test function with many inputs. `test_triage.py` uses it to test all six layers with one function.

**Hooks and plugins:** pytest calls functions named `pytest_*` at fixed moments (when options are parsed, after each test phase, at the end). A file that implements hooks is a **plugin**. `framework/pytest_plugin.py` is our plugin.

**`conftest.py`:** a special file pytest loads automatically. Fixtures defined in it are available to all tests in that folder and below.

**Phases:** each test has three phases, **setup** (fixtures before `yield`), **call** (the test body) and **teardown** (fixtures after `yield`). Each phase produces a *report* with an outcome: passed, failed or skipped.

**pytest-rerunfailures** adds `--reruns N`. A failed test is re-run up to N times. Attempts that will be retried get the outcome `rerun`.

**pytest-cov** adds `--cov` to measure coverage with `coverage.py`.

**JUnit XML** (`--junitxml=report.xml`) is a standard result format that CI systems (Jenkins, GitLab, GitHub) can display.

### UI Automator and uiautomator2

**UI Automator** is Google's framework for testing the UI *across apps*, including system UI such as Settings, which you did not write. It reads the screen's accessibility tree (every button and text with its properties) and can click, type and scroll.

UI Automator itself is Java and runs on the device. **uiautomator2** is a Python library that installs a small helper app on the device. Python sends it requests (through an `adb` port-forward), and the helper performs them with UI Automator. That lets us write UI tests in Python:

```python
d = uiautomator2.connect("emulator-5554")
d(textMatches="(?i)^network (&|and) internet$").wait(timeout=5)   # wait for the element
d(textMatches="(?i)^network (&|and) internet$").click()
d.press("back")
```

*Why not Appium?* Appium supports many platforms by adding a WebDriver server layer. For Android-only system testing that layer adds setup, latency and failure points you do not need. uiautomator2 is lighter and faster.

### Espresso and instrumentation

**Espresso** is Google's UI test framework for testing *your own app*. Its tests are written in Java/Kotlin and run **inside the app's process** on the device. Its big advantage is **automatic synchronization**: before every action and check, Espresso waits until the app's main thread is idle, so tests need no sleeps.

```java
onView(withId(R.id.increment_button)).perform(click());
onView(withId(R.id.counter_text)).check(matches(withText("1")));
```

**Instrumentation** is the Android mechanism that runs test code in the same process as the app under test. The test code is packaged in a separate *test APK* (`com.annant.counter.test`). It is started with:

```
adb shell am instrument -w -r com.annant.counter.test/androidx.test.runner.AndroidJUnitRunner
```
`-w` waits for completion and `-r` prints raw, machine-readable status lines. Each test reports status code `1` (started) then `0` (passed), `-2` (assertion failed), `-1` (error), or `-3`/`-4` (ignored or assumption failed). `framework/instrument.py` parses these lines, which lets the Python runner run Java tests and report them like any other test.

| | UI Automator (uiautomator2) | Espresso |
|---|---|---|
| Tests | any app, including system UI | only your own app |
| Language here | Python | Java |
| Runs | outside the app | inside the app process |
| Synchronization | you wait explicitly | automatic (waits for idle) |
| Typical use | system flows: Settings, notifications | an app's screens in depth |

### JaCoCo

**JaCoCo** (Java Code Coverage) instruments the app's compiled bytecode so that every executed line is recorded. Enabling `enableAndroidTestCoverage true` in Gradle and running `./gradlew createDebugCoverageReport` gives an HTML report of which lines of the app the Espresso tests covered.

### Gradle

**Gradle** is the build tool for Android apps. It compiles Java, packages the APK and runs tests. The **Gradle wrapper** (`gradlew`, `gradlew.bat`, `gradle/wrapper/*`) is a small script plus jar that downloads the exact Gradle version the project needs, so everyone builds with the same version. The **Android Gradle Plugin (AGP)** teaches Gradle how to build Android apps.

### Jank and `dumpsys gfxinfo`

The screen refreshes 60 times per second (some phones 90 or 120). At 60 Hz the app has **16.67 ms to produce each frame**. A frame that misses its deadline is a **janky frame**: the user sees a stutter.

`dumpsys gfxinfo <package>` reports the rendering statistics of an app since the last reset:
```
Total frames rendered: 412
Janky frames: 37 (8.98%)
50th percentile: 6ms
90th percentile: 13ms
99th percentile: 42ms
```
**Percentiles:** the 90th percentile is 13 ms, which means 90% of frames took 13 ms or less. Averages hide stutters. High percentiles show them.

Our jank test resets the counters, scrolls Settings 10 times, reads the stats and gates the janky percentage against the baseline.

### Perfetto

**Perfetto** is Android's system-wide tracing tool (built in since Android 9, on by default since 11). It records *what every CPU was doing, millisecond by millisecond*: which thread ran on which core (`sched`), CPU frequencies (`freq`), and markers that the framework emits for every frame (`gfx`, `view`) and for activity and window events (`am`, `wm`). You open the trace file at **ui.perfetto.dev** and see a timeline. When gfxinfo says "8% jank", Perfetto shows *why*: for example, the main thread doing disk I/O during the scroll.

```
adb shell perfetto -o /data/misc/perfetto-traces/trace -t 10s sched freq gfx view
adb pull /data/misc/perfetto-traces/trace
```

Three more Perfetto ideas this project uses:

- **Trace config.** Instead of the short command-line form above, a real setup writes a *config file* (text protobuf) that lists **data sources**: `linux.ftrace` (kernel scheduling + atrace markers), `linux.process_stats` (process names), `android.surfaceflinger.frametimeline` and `android.log`. The config is pushed to the phone and piped into `perfetto --txt -c -`.
- **Frame timeline (Android 12+).** SurfaceFlinger records, for *every frame of every app*, when it was **expected** to be shown and when it **actually** was, and labels late frames with a **jank type**: `App Deadline Missed` (the app was too slow), `Buffer Stuffing` (the app queued frames ahead; not a user-visible jank), `SurfaceFlinger CPU Deadline Missed` (the compositor was slow), `Prediction Error`, and so on. This is more precise than gfxinfo: it tells you *who* missed the deadline.
- **Trace Processor.** A trace is a database. The `perfetto` Python package starts `trace_processor_shell` and lets you run **SQL** on it, for example "all `actual_frame_timeline_slice` rows of process `com.android.settings` where `jank_type` is an app jank". That is how the project turns a trace into a number that a regression gate can check.
- **Boot tracing (Android 13+).** If you put a config at `/data/misc/perfetto-configs/boottrace.pbtxt` and set `persist.debug.perfetto.boottrace=1`, Android starts tracing automatically during the **next boot**, as soon as `/data` is available. The trace shows when zygote, system_server, SystemUI and the launcher started, so you can see *which phase* of boot got slower, not just that boot got slower.

### CTS, VTS, GTS and Trade Federation

- **CTS (Compatibility Test Suite)** is Google's official suite of about a million tests. A device must pass it to be called "Android compatible" and to ship Google apps. It is organized in **modules** (for example `CtsGestureTestCases`).
- **VTS (Vendor Test Suite)** tests the HAL and kernel interfaces (the vendor side of Treble).
- **GTS** covers Google Mobile Services requirements (licensed partners only).
- **CTS Verifier** is a manual app for things that cannot be automated (camera field of view, sensors).
- **Trade Federation ("tradefed")** is the Java test harness that runs CTS and VTS. `cts-tradefed run commandAndExit cts -m <module>` runs one module and writes `results/<timestamp>/test_result.xml`.

### GitHub Actions and CI

**CI (Continuous Integration)** means that every code change is built and tested automatically. **GitHub Actions** is GitHub's CI service. A **workflow** file (`.github/workflows/ci.yml`) says *when* to run (on push or pull request) and *what* to run, as **jobs** made of **steps**, on a fresh cloud virtual machine (a **runner**). If a step fails, the job fails, the pull request shows a red ✗, and the change can be blocked from merging. That is the **gate**.

Running an Android emulator in CI needs hardware virtualization (**KVM** on Linux). The community action `reactivecircus/android-emulator-runner` creates and boots an emulator, runs your script and shuts it down.

### git bisect

`git bisect` finds **the commit that introduced a bug** by binary search. You tell it one bad commit (HEAD) and one good commit (an old one). It checks out the commit in the middle, you test it, and it halves the range again. 20 commits need about 5 tests (log₂20 ≈ 4.3) and 1000 commits need only about 10. With `git bisect run <script>` it is fully automatic: the script's exit code says good (0), bad (1–127 except 125) or "cannot test, skip" (125).

The job description says: *"bisect failures to specific commits."*

---

# Part 3: Architecture

## 3.1 The layers of the framework

```
┌────────────────────────────────────────────────────────────────────────┐
│ CI/CD: GitHub Actions (.github/workflows/ci.yml)                       │
│   job "unit"   -> pytest tests/unit + coverage          (no device)    │
│   job "device" -> boot emulator -> scripts/ci_device_tests.sh          │
├────────────────────────────────────────────────────────────────────────┤
│ TESTS (pytest)                                                         │
│   tests/unit/*     logic tests with a fake adb                         │
│   tests/device/*   smoke, settings UI, UI toggles, connectivity,       │
│                    battery, perf (gfxinfo + Perfetto), espresso bridge,│
│                    demo failures                                       │
│   tests/device/conftest.py  fixtures: device session, logs, evidence   │
├────────────────────────────────────────────────────────────────────────┤
│ PYTEST PLUGIN (framework/pytest_plugin.py)                             │
│   options, result recording -> history.json, triage & perf summaries  │
├────────────────────────────────────────────────────────────────────────┤
│ LIBRARY (framework/)                                                   │
│   device.py  connectivity.py  battery.py   <- "what" to do on a device │
│   ui_settings.py                           <- UI Automator helpers     │
│   triage.py  perf.py  report.py            <- analysis of results      │
│   trace_analysis.py                        <- Perfetto SQL -> numbers  │
│   instrument.py  cts.py                    <- Level 2 integrations     │
│   waits.py                                 <- explicit waits           │
├────────────────────────────────────────────────────────────────────────┤
│ ADB WRAPPER (framework/adb.py): commands, timeouts, errors, -s serial  │
├────────────────────────────────────────────────────────────────────────┤
│ adb server -> USB/TCP -> adbd on: Emulator | Phone 1 | Phone 2 ...     │
└────────────────────────────────────────────────────────────────────────┘
          outputs: results/  logs/  failures/  history.json  perf_history.csv
```

**The single most important design rule: only `adb.py` runs processes.** Every other module calls `Adb.shell(...)`. Because of that one rule:

- every command automatically has a timeout and a clear error message;
- multi-device support is one constructor argument (`Adb("emulator-5556")`);
- unit tests can replace the real device with a fake. This is *dependency injection*: the `Adb` class accepts a `runner` function, and tests pass a fake runner that returns canned output.

## 3.2 What happens during one device test run

Here is the sequence when you type `pytest tests/device -v --reruns 1`:

```
pytest starts
 ├─ loads conftest.py (root) -> loads framework/pytest_plugin.py
 │     pytest_addoption      : registers --serial, --results-dir, --run-slow ...
 │     pytest_configure      : creates the RunRecorder (history) and empty summary lists
 ├─ collects tests in tests/device
 │     pytest_collection_modifyitems: skip "slow"/"demo" unless asked; move "reboot" tests last
 │
 ├─ first test needs fixture device_session (scope=session)  ── runs ONCE
 │     list_devices() -> pick the serial (or skip/fail with a clear reason)
 │     wait_for_boot()  -> adb wait-for-device, then poll sys.boot_completed == 1
 │     build_info()     -> fingerprint, model, Android version, patch level
 │     prepare()        -> animations off, stay awake, wake + unlock
 │     write results/build_info.json, add properties to the JUnit report
 │
 ├─ for EACH test:
 │     device_logs fixture (autouse), before:  remember device time, logcat -c
 │     ── test body runs (e.g. toggle Wi-Fi, wait_until state changes) ──
 │     pytest_runtest_makereport: stores the result on the test (item.rep_call)
 │     device_logs fixture, after:
 │        save logcat -> results/logs/<test>.log
 │        if FAILED: collect evidence -> results/failures/<test>/
 │                   (logcat, dumpsys activity, dmesg, fresh tombstones, screenshot)
 │                   triage -> triage.txt + remembered for the summary
 │        elif logcat has FATAL EXCEPTION / ANR: collect evidence, triage, FAIL the test
 │     pytest_runtest_logreport: RunRecorder records setup/call/teardown outcomes
 │     if it failed and --reruns 1: the whole test runs again (attempt 2)
 │
 ├─ session ends: device_session teardown restores animation settings
 │     pytest_sessionfinish: append this run to results/history.json
 │     pytest_terminal_summary: print "device under test", "performance",
 │                              "failure triage" sections
 └─ exit code 0 (all passed) or 1 (something failed) -> CI gate uses this
```

## 3.3 The results folder

```
results/
├── build_info.json                  # which build was tested
├── history.json                     # every run: outcome + attempts of every test
├── perf_history.csv                 # every perf measurement with build + verdict
├── logs/<test>.log                  # logcat of every test (passed or not)
├── failures/<test>[__attemptN]/     # only for failed tests
│   ├── logcat.txt
│   ├── dumpsys_activity.txt
│   ├── dmesg.txt                    # "<empty: needs root>" on user builds
│   ├── tombstones.txt               # listing (needs root)
│   ├── tombstone_XX.txt             # only tombstones written DURING the test
│   ├── screenshot.png
│   └── triage.txt                   # the layer guess with evidence
└── traces/settings_scroll.perfetto-trace
```

`results/` is in `.gitignore` because real device logs can contain personal data (account names, Wi‑Fi names, locations). **Never commit real device logs to a public repository.**

---

# Part 4: How it was built, step by step

Each step says **what** was built, **why**, and walks through the important code. Open the file next to this guide.

## Step 1: Set up the machine

You need four things:

1. **Python 3.10 or newer.** The framework language.
2. **Android Studio.** It brings the Android SDK, the `adb` tool (in `platform-tools`), the emulator, and a JDK for building the sample app.
3. **An emulator (AVD, Android Virtual Device).** In Android Studio: *Device Manager → Create device → Pixel 6 → a system image (API 34 "Google APIs", x86_64 on Intel/AMD or arm64 on Apple Silicon) → Finish → ▶ Start*.
   *Why "Google APIs" and not "Google Play"?* Google APIs images allow `adb root`, which the HAL-crash demo and tombstone reading need. Play images behave like locked customer phones.
4. **`adb` on your PATH.** Check with `adb devices`; you should see `emulator-5554   device`. If `adb` is "not found", see Part 5.1. Alternatively set the `ADB` environment variable to adb's full path. `framework/adb.py: find_adb()` checks `$ADB`, then `PATH`, then `$ANDROID_HOME/platform-tools`.

Then create a virtual environment (an isolated Python install for this project) and install the dependencies:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

`requirements.txt` lists: `pytest` (runner), `pytest-rerunfailures` (retries), `pytest-cov` + `coverage` (coverage), `uiautomator2` (UI Automator from Python). Versions are given as minimums (`>=`). For a fully reproducible install, run `pip freeze > requirements.lock` once everything works.

## Step 2: Project skeleton and configuration files

```
framework/   tests/unit/   tests/device/   scripts/   sample-app/   docs/   .github/workflows/
```

**`pytest.ini`** configures pytest:
```ini
[pytest]
testpaths = tests          # plain `pytest` looks only in tests/
pythonpath = .             # so `import framework` works from any test file
addopts = -ra              # always print a short reason for every skip/failure
markers = ui: ... perf: ... slow: ... reboot: ... demo: ... real_device: ...
```
Declaring markers documents them and stops pytest from warning about unknown marks.

**Root `conftest.py`** is just one line:
```python
pytest_plugins = ["framework.pytest_plugin", "pytester"]
```
This loads our plugin for every test folder. `pytester` is pytest's built-in tool for testing pytest plugins, used by one unit test.

**`.gitignore`** excludes the virtualenv, caches, coverage files, Android build output and `results/`.

**`.coveragerc`** tells coverage to measure only the `framework` package, including branches.

**Why separate `tests/unit` and `tests/device`?** Unit tests must run anywhere (a laptop without a phone, the first CI job). Device tests need hardware. Keeping them in separate folders means `pytest tests/unit` never touches a device, and `tests/device/conftest.py` (which connects to the device) only affects device tests.

## Step 3: `framework/waits.py`, explicit waits

```python
def wait_until(condition, timeout=30, interval=0.5, message="condition not met"):
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{message} (waited {timeout:.0f}s)")
        time.sleep(interval)
```

**Why it exists:** device operations are asynchronous. After `svc wifi disable`, Wi‑Fi turns off *some time later*. A fixed `sleep(2)` is wasted time on a fast device and too short on a slow one, so it causes flaky tests. `wait_until` checks every 0.5 s and returns **the moment** the condition is true. If the condition never becomes true it fails with a readable message.

**Details worth explaining in an interview:**
- `time.monotonic()` is used instead of `time.time()` because the wall clock can jump (NTP sync, daylight saving). A monotonic clock only moves forward.
- It returns the condition's value, so `wait_until(lambda: find_element())` both waits and gives you the element.
- It checks *once more* after the deadline before failing, so a slow condition is not falsely failed.

## Step 4: `framework/adb.py`, the ADB wrapper

This is the foundation. Walk through it top to bottom.

**Errors.** Three exception classes give clear, specific failures:
- `AdbError`: the command exited non-zero. The message includes the exact command, the exit code, stderr and stdout, so you never have to guess what failed.
- `AdbTimeout`: the command hung longer than its timeout.
- `AdbNotFound`: `adb` is not installed. The message says how to fix it.

**The runner, for dependency injection.**
```python
def subprocess_runner(cmd, timeout, binary=False) -> CommandResult:
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    ...
```
`subprocess.run` starts a process, waits for it and captures its output. `timeout=` kills it if it hangs, which is essential because a wedged device must never hang the whole test run forever. Output is decoded as UTF-8 with `errors="replace"`, because device logs sometimes contain invalid bytes and a decoding crash must not kill a test. The `Adb` class takes the runner as a parameter (`Adb(serial, runner=...)`). Production uses `subprocess_runner`; unit tests pass `FakeRunner`. The code under test cannot tell the difference.

**Device discovery.** `parse_devices()` turns `adb devices -l` output into `DeviceEntry(serial, state, details)` objects. It skips the header and the `* daemon started` lines. `list_devices()` runs the command and parses it.

**The `Adb` class.** One object = one device.
```python
def _cmd(self, args):                 # builds: ["adb", "-s", serial, *args]
def run(self, *args, timeout=30, check=True) -> str     # adb <args>, returns stdout
def shell(self, command, timeout=30, check=True) -> str # adb shell "<command>"
```
- `check=True` raises `AdbError` on failure. `check=False` returns the output anyway, for commands where failure is an acceptable answer (for example `pidof` when the process does not exist).
- Since Android 7, `adb shell` returns the device command's exit code, so `check=True` also catches commands that fail *on the device*.

**`is_booted()`** returns `getprop sys.boot_completed == "1"` and **never raises**. While a device reboots, `adb shell` fails ("device offline"). For a polling loop that just means "not booted yet", not an error.

**`wait_for_boot()`** runs in two stages. `adb wait-for-device` blocks until the adb transport exists (kernel + adbd up). Then it polls `is_booted()` until Android itself reports boot complete. It returns the seconds waited.

**`reboot_and_measure()`** has a subtle bug avoided, and this is a great interview story:
```python
self.run("reboot")
wait_until(lambda: not self.is_booted(), ...)   # 1. wait until it is really DOWN
self.wait_for_boot(...)                          # 2. then wait until it is UP
```
Right after `adb reboot` returns, the device has not shut down yet and still answers `sys.boot_completed = 1`. A naive implementation would immediately see "1" and measure a boot time of 0.1 s. Waiting for the device to go down first makes the measurement correct. `test_reboot_waits_for_device_to_go_down_first` in the unit tests proves it.

**Other helpers:** `logcat_clear()` returns False instead of crashing, because some devices refuse to clear some buffers. `logcat_dump()` uses `-d -v threadtime`. `screenshot()` uses `exec-out` (not `shell`) because `exec-out` passes binary data unchanged, while `shell` could alter line endings in the PNG. Plus `pull`/`push`.

## Step 5: `framework/device.py`, knowing and preparing the device

**`parse_getprop` / `build_info`:** one `adb shell getprop` call returns *all* properties as `[key]: [value]` lines. A regex parses them into a dict, and `build_info_from_props` builds a `BuildInfo` with fingerprint, model, manufacturer, Android version, SDK (API level), security patch, build type and emulator detection. One call instead of eight is faster, and parsing is a pure function that is easy to unit-test.

**`is_emulator_props`:** emulators report `ro.kernel.qemu=1` or `ro.boot.qemu=1` (QEMU is the virtual machine under the emulator), `ro.hardware=ranchu` or `goldfish` (the emulator's virtual board names), or model names starting with `sdk_`.

**`has_feature`:** `pm list features` lists hardware features (`feature:android.hardware.bluetooth`). Tests check this before testing hardware that may not exist.

**What is on screen:**
- `focused_package()` parses `dumpsys window` for `mCurrentFocus=Window{hash u0 com.pkg/com.pkg.Activity}`. If no window has focus (it can be `null` during transitions), it falls back to the resumed activity in `dumpsys activity activities`. Different Android versions print different field names (`topResumedActivity`, `mResumedActivity`), so the regex accepts all of them.
- `home_package()` asks Android which app handles the HOME intent: `cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME`. **Why not hard-code the launcher?** It differs per build: `com.android.launcher3` on AOSP, `com.google.android.apps.nexuslauncher` on Pixel, something else on an Ai+ phone. Asking the OS makes the test portable.

**`prepare()` / `restore()`:** before testing:
1. Set the three animation scales (`window_animation_scale`, `transition_animation_scale`, `animator_duration_scale`) to 0. Animations make elements move and appear late, which is a top cause of flaky UI tests.
2. `svc power stayon true` keeps the screen on while charging, so the device does not sleep mid-test.
3. `wake_and_unlock()`: `KEYCODE_WAKEUP` turns the screen on, `wm dismiss-keyguard` removes a swipe lock screen (Android 8+), and key 82 (MENU) unlocks older builds. (A PIN or pattern lock cannot be removed this way; test devices should have no secure lock.)

The original animation values are returned and restored at the end, so you leave the device as you found it.

## Step 6: `framework/pytest_plugin.py`, the glue

**`pytest_addoption`** registers our command-line options: `--serial`, `--results-dir`, `--require-device`, `--run-slow`, `--run-demo-failures`, `--no-crash-check`, `--crash-ignore`, `--boot-runs`, `--perf-tolerance`, `--max-jank-percent`. `--serial` defaults to the `ANDROID_SERIAL` environment variable, the same convention adb itself uses.

**`pytest_configure`** creates the `RunRecorder` and empty lists for the summaries, stored in `config.stash`, pytest's type-safe place for plugin data.

**`pytest_collection_modifyitems`** runs after tests are collected:
- adds a skip to `slow` tests unless `--run-slow`, and to `demo` tests unless `--run-demo-failures`;
- **sorts tests marked `reboot` to the end.** A reboot breaks the UI Automator connection and resets state, so it must not run in the middle. `sort` is stable, so everything else keeps its order.

**`pytest_runtest_makereport`** (a *hookwrapper*: it runs around pytest's own implementation) attaches each phase's report to the test item as `item.rep_setup`, `item.rep_call` and `item.rep_teardown`. That is how a fixture's teardown can ask "did the test I just ran fail?" (`request.node.rep_call.failed`). This is a standard pytest pattern.

**`pytest_runtest_logreport`** is called for every phase of every attempt (including reruns) and feeds the `RunRecorder`.

**`pytest_sessionfinish`** saves the run to `results/history.json`.

**`pytest_terminal_summary`** prints three extra sections at the end: **device under test**, **performance** and **failure triage**.

**`safe_name`** turns a test ID such as `tests/device/test_x.py::test_y[param]` into a file-name-safe string.

## Step 7: `tests/device/conftest.py`, the device fixtures

**`_resolve_serial`** decides which device to test:
- `--serial` given: use it if it is ready, otherwise explain which devices are ready.
- exactly one ready device: use it.
- none: a message that also lists devices in `unauthorized`/`offline` state, which is the most common setup mistake.
- several: ask for `--serial` or point to `python -m framework all-devices`.

**`device_session` (session scope)** finds the device, waits for boot (240 s budget), reads build info, prepares the device, writes `build_info.json`, puts the fingerprint into the run history and into the JUnit report (`record_testsuite_property`), yields, and restores the settings at the end. If no device is found it **skips** all device tests with the reason, so `pytest` on a laptop without a phone does not crash. With `--require-device` (used in CI) it **fails** instead, because a CI gate that silently skips everything would be a green build that tested nothing.

**`adb`, `build`, `ui`, `perf_gate`** are small fixtures so tests ask only for what they need. `ui` uses `pytest.importorskip("uiautomator2")`: if the library is missing, the UI tests skip with an install hint instead of crashing.

**`device_logs` (autouse, every test)** is the heart of the evidence pipeline:
1. Before the test it records the device's clock (`date +%s`) and clears logcat.
2. After the test it saves logcat to `results/logs/<test>.log`. With retries, the attempt number is added (`__attempt2`) so the failed first attempt's evidence is not overwritten. That evidence is exactly what you need to debug a flaky test.
3. **If the test failed** it calls `collect_failure_evidence()`, a "bugreport-lite": logcat, `dumpsys activity`, the last 400 lines of `dmesg`, the tombstone listing, **only tombstones written after the test started** (comparing file modification times with the remembered device clock; an old unrelated crash would mislead the triage), and a screenshot. Then it runs triage and saves `triage.txt`.
4. **Crash check:** if the test *passed* but logcat contains an app crash, a framework crash, a watchdog or an ANR, the test is failed anyway. The assertions may pass while an app crashed in the background, and that is still a bug. Packages in `--crash-ignore` are excluded (useful in CI, where preinstalled Google apps sometimes crash on emulators). Because this happens in the teardown phase, pytest reports it as an **ERROR at teardown** rather than a FAILED test.

Every evidence command is wrapped in `_try`: evidence collection must never crash the run, and a missing piece is written as `<could not collect: reason>`.

## Step 8: `tests/device/test_smoke.py`

Smoke tests are the fast "is it alive?" checks. If these fail, nothing else matters.

| Test | Checks | Why |
|---|---|---|
| `test_boot_completed` | `sys.boot_completed == 1` | Android finished booting |
| `test_build_fingerprint_present_and_well_formed` | regex `brand/product/device:release/id/incremental:type/tags` | an empty or malformed fingerprint means a broken build config, and every report depends on it |
| `test_security_patch_level_present` | `YYYY-MM-DD` | monthly security patch builds are part of the job |
| `test_system_server_running` | `pidof system_server` returns a PID | no system_server means no Android framework |
| `test_core_system_services_registered` | `activity`, `package`, `window`, `power` appear in `service list` | the core Binder services exist |
| `test_home_screen_focused_after_home_key` | press HOME (key 3), wait until the launcher has focus | input, window manager and launcher all work together |

## Step 9: `tests/device/test_settings_ui.py`, UI Automator

```python
adb.shell("am start -W -S -a android.settings.SETTINGS")   # -W wait for launch, -S fresh process
find_network_item(ui).click()                               # waits, scrolls if needed
assert ui(textMatches=NETWORK_PAGE).wait(timeout=10)        # Internet / Wi-Fi visible
ui.press("back")
assert ui(textMatches=NETWORK_ITEM).wait(timeout=10)        # back on the main screen
```
Design choices:
- **Launch through an intent action, not by tapping the app icon.** It is faster, does not depend on the launcher layout, and `-S` gives a clean starting state.
- **Only waits, never sleeps.** `.wait(timeout=...)` returns as soon as the element exists.
- **Regex text matching:** `(?i)^network (&|and) internet$` handles different wordings, and `wi.?fi` handles Android's habit of writing "Wi‑Fi" with a **non-breaking hyphen** (Unicode U+2011), which a literal `"Wi-Fi"` string would never match. This kind of detail separates someone who has really run UI tests from someone who has not.
- **Scroll fallback:** on a small screen the item may be below the fold, so the test scrolls until it appears.

## Step 10: `tests/device/test_connectivity.py`

Pattern: **remember → change → wait for the system to confirm → restore in teardown.**

`framework/connectivity.py` hides version differences:
- Wi‑Fi state: try `cmd wifi status` ("Wifi is enabled", Android 11+), fall back to `dumpsys wifi` ("Wi-Fi is enabled"). Toggle with `svc wifi enable|disable`.
- Airplane mode: `cmd connectivity airplane-mode enable|disable` (Android 11+), read with `settings get global airplane_mode_on`.
- Bluetooth: `cmd bluetooth_manager enable` (newer), fall back to `svc bluetooth` (older). Read `dumpsys bluetooth_manager`.

The `restore_radios` fixture restores **airplane mode first, then Wi‑Fi**, because turning airplane mode off can itself turn Wi‑Fi back on. Restoring in the wrong order can leave the device in a different state than it started.

**Bluetooth skips only when it truly cannot run.** Recent emulator images (Android 13+) ship a virtual Bluetooth controller ("netsim" / rootcanal), so the test runs there too. It skips with a clear reason only when `has_feature("android.hardware.bluetooth")` is false or `dumpsys bluetooth_manager` gives no readable state (common on older images), instead of faking a pass. On real phones it always runs. Some radio behaviour (pairing, real RF) can still only be tested on hardware, which is why companies keep device labs.

## Step 11: `tests/device/test_battery.py`, and faking device state

`dumpsys battery` prints the battery service's state. `framework/battery.py: parse_dumpsys_battery` turns its indented `key: value` lines into a dict.

Tests: level between 0 and 100; status is a known `BatteryManager` constant (1 unknown, 2 charging, 3 discharging, 4 not charging, 5 full); temperature (in tenths of °C) is sane.

**Faking state:** `dumpsys battery set level 15` makes Android *believe* the battery is at 15%, and `dumpsys battery unplug` makes it believe the charger was removed. Low-battery behaviour can be tested in seconds instead of draining a phone for hours. The `fake_battery` fixture **always** runs `dumpsys battery reset` in teardown. Forgetting that would leave the device reporting 15% forever, which would break later tests and confuse the next person.

## Step 12: `framework/triage.py`, layer triage

Built directly from the signature table in Part 2.3.

**Data model:**
- `Layer` is an enum: KERNEL, HAL, FRAMEWORK, APP, SELINUX, UNKNOWN.
- `Finding(layer, rule, evidence line, line number, source file, process)`.
- `TriageResult(layer, findings)` has `.primary`, `.summary()` and `.to_text()`.

**`triage_text(text, source)`** scans line by line. The order of checks matters. For example, `FATAL EXCEPTION IN SYSTEM PROCESS` must be checked before the plain `FATAL EXCEPTION: ` app rule, otherwise a framework crash would be labelled as an app crash. For an app crash the crashing process is on one of the next lines (`Process: com.x, PID: n`), so the code looks ahead up to 5 lines. For native crashes, `classify_native_process()` decides HAL, framework or app from the process name or path.

**`triage(logs)`** combines findings from several files (logcat, tombstones, dmesg), **removes duplicates** (the same crash appears in both logcat and the tombstone), and **sorts by `PRIORITY`**: kernel 0, HAL 1, framework 2, app crash 3, ANR 4, SELinux 5. The deepest layer becomes the primary finding, because the deepest failure is usually the cause and the others are symptoms (Part 2.3).

**Known-harmless noise is filtered.** On a locked user build, Perfetto's own daemon `traced_probes` triggers SELinux denials (for example reading `tracefs/current_tracer`) every time a trace runs. These are expected, so denials from the tracing daemons (`traced_probes`, `traced`, `perfetto`) are ignored; otherwise every failing perf test would be wrongly blamed on SELinux. This, too, was found on a real run.

**It is a first guess, not a verdict.** It speeds up a human by pointing at the most likely layer and the exact evidence line. It can be fooled: an unrelated crash in the same time window, or a bug that leaves no crash signature (a wrong value on screen). In that case it honestly says UNKNOWN, "likely a test assertion or timing problem".

You can run it on any saved log: `python -m framework triage results/failures/<test>/`. Gzipped logs (`*.txt.gz`, the way CTS/tradefed stores them) are read transparently.

**Dropbox: the crash archive that works without root.** Android's `DropBoxManager` keeps a copy of every app crash, ANR, system_server crash, watchdog and native tombstone. `adb shell dumpsys dropbox --print <date>` prints them, each entry starting with a header such as `2026-12-11 10:15:02 data_app_crash (text, 1520 bytes)`. This matters because on a locked **user** build (like a Google Play emulator image or a retail phone) `/data/tombstones` and `dmesg` are not readable, but dropbox is. `triage_dropbox()` maps the **tag** straight to a layer: `data_app_crash` → APP, `system_server_crash`/`system_server_watchdog` → FRAMEWORK, `SYSTEM_TOMBSTONE*` → classified by the crashing binary (a `/vendor/...` or `android.hardware.*` path → HAL), `SYSTEM_LAST_KMSG` → kernel. Newer tombstones are stored as binary protobuf, so the code pulls the binary's path out of the readable strings. The failure fixture records the device time when the test starts and keeps only the dropbox entries written **during that test**, so an old crash from yesterday is never blamed.

## Step 13: `framework/perf.py`, performance and the regression gate

**Boot time:** `measure_boot_time(adb, runs=3)` calls `reboot_and_measure` three times and `BootResult.median` gives the median (see Part 2.4 for why).

**Jank:** `parse_gfxinfo` extracts total frames, janky frames and percentage, and the 50/90/95/99th percentiles. Detail: newer Android prints both `Janky frames:` and `Janky frames (legacy):`. The regex is anchored on `Janky frames:` with the colon directly after the words, so the legacy line is not matched by mistake. A unit test checks exactly this.

**Perfetto:** `trace_config()` builds the text-proto config (Part 2.5). `capture_perfetto` pushes it to `/data/local/tmp`, runs `cat config | perfetto --txt -c - -o <trace>` on the device (piping through `cat` because on older Android SELinux stops perfetto reading files from `/data/local/tmp` directly), pulls the trace and cleans up. On Android 9/10 it first runs `setprop persist.traced.enable 1`, because the tracing daemons are off by default there. `arm_boot_trace()` / `collect_boot_trace()` do the boot-tracing dance from Part 2.5 and always switch the property off again afterwards, so the next normal reboot is not traced.

**`PerfStore`, the baseline and the gate:**
- Every measurement is appended to `results/perf_history.csv` with timestamp, fingerprint, model, serial, value, baseline, limit and status.
- **Baseline** = the median of the last 5 *passing* samples of the same metric **on the same device model**. Two details:
  - *Same model*: a budget phone and a flagship boot at different speeds, so comparing them would be meaningless.
  - *Only passing samples*: if a regressed value were added to the baseline, the baseline would drift upward and the gate would slowly accept the regression ("boiling frog"). A unit test proves this does not happen.
- **Limit** = `max(baseline × (1 + tolerance), baseline + min_slack)`. The `min_slack` handles tiny baselines: 20% worse than 0.5% jank is 0.6%, which is pure noise and would fail builds randomly. With a 5-point slack, the limit is 5.5%.
- **Warm-up:** the first 3 samples of a metric (`--perf-warmup 3`) are only collected, never gated; after that the baseline is their median. This was added after a real run: the very first Perfetto jank sample on the emulator was a lucky 17%, and the next normal runs (36%, 41%) were all flagged as regressions against it. Because failed samples never enter the baseline, a single lucky first value would have failed the gate forever. One sample is not a baseline.
- An optional hard ceiling (`--max-jank-percent`) can be added.

## Step 14: `tests/device/test_perf.py`

- **`test_settings_scroll_jank`:** open Settings in a fresh process, **then** reset gfxinfo, then swipe 10 times (alternating up and down), read the stats and gate the jank %. The order matters: opening Settings with `-S` starts a new process, which would wipe counters reset before it. This exact ordering bug was found and fixed while building the project.
- **`test_perfetto_jank_during_scroll`:** recording blocks for the trace duration, so it runs in a background **thread** while the main thread scrolls. Errors inside the thread are collected and re-raised in the main thread, because an exception in a thread otherwise disappears silently. The pulled trace is analysed by `framework/trace_analysis.py` (Step 22) and the jank % is gated like the gfxinfo number. The metric name records whether it came from the frame timeline or the older Choreographer fallback, so the two are never mixed in one baseline. Needs `pip install perfetto` (the test skips with that reason otherwise).
- **`test_boot_time`:** marked `slow` and `reboot`, so it only runs with `--run-slow` and always runs last. It gates the median of 3 reboots, then (Android 13+) arms a boot trace, reboots once more, pulls the trace, prints the boot phases and gates "launcher started at N s". It unlocks the device again after the reboots.

## Step 15: `framework/report.py`, run history and flaky detection

**`RunRecorder.record()`** receives every phase report. The logic:
- outcome `rerun` (from pytest-rerunfailures): record a failed attempt, the test will run again;
- setup `skipped` → skipped; setup `failed` → error;
- call → the outcome (passed/failed);
- teardown `failed` → error (the crash check fired after the body passed).

So a flaky test ends up as `{"outcome": "passed", "attempts": ["failed", "passed"]}`.

**`save()`** appends the run to `history.json` using an **atomic write**: it writes a temporary file and then renames it over the old one (`os.replace`). If the process is killed mid-write, the old history is intact instead of half-written and corrupt.

**`flaky_tests(history)`** groups by (test, build). A test is flaky if it *recovered by retry* in any run, or it has *both passes and fails* on the same build. **`consistent_failures`** lists tests that failed in every run of a build: those are real regressions.

To show it, run the suite several times: `python -m framework loop --runs 5`, then read the report.

## Step 16: Unit tests and the fake device (`tests/unit/`)

**`fakes.py: FakeRunner`** is a fake adb. It receives the command list the framework built, strips `adb -s <serial>`, looks up the rest (for example `"shell getprop sys.boot_completed"`) in a dict of canned responses, and **records every call**. A response can be a string, a `CommandResult` (to simulate exit codes), an exception (to simulate timeouts or an offline device), or a function (to return a different value on each call, such as `"" → "" → "1"` for a booting device).

**`data/`** holds realistic sample outputs: a log for each failure layer, plus gfxinfo, dumpsys battery, getprop, dumpsys window, raw instrumentation output and a CTS result XML.

What the 92 unit tests prove (selection):
- `-s serial` is passed. Non-zero exits raise with stderr in the message. Timeouts propagate.
- `wait_for_boot` polls until `1` and times out properly. **The reboot measurement does not stop at the stale "1".**
- Every triage layer is detected with the right process. **Root cause beats symptom.** Duplicates are merged. A clean log gives UNKNOWN.
- gfxinfo parsing ignores the legacy line. Median ignores outliers. **The gate catches a regression, a failed sample does not poison the baseline, and baselines are per device model.**
- The recorder handles rerun→pass, teardown crash and skip. Flaky vs regression is distinguished across builds.
- Instrumentation parsing (pass, fail with a multi-line stack, process crash). CTS XML parsing and **per-failure CTS triage**.
- **Dropbox** parsing, the "only entries since the test started" filter, and the HAL tombstone recovered from a binary entry. Gzipped logs.
- The exact `push → cat | perfetto → pull → rm` command sequence of a capture, and boot tracing armed then disarmed.
- `set_switch` finds the Settings switch in each of the three layouts, taps it once, and does nothing when it is already right (a fake UI object stands in for the screen). A fake multi-page Settings checks that `open_bluetooth_page` reaches the switch on both the Android 14 and the Android 15+ layout.
- **Real trace analysis:** `scripts/fetch_test_traces.py` downloads two public traces from the Perfetto project (SHA-256 checked). The tests assert the exact frame and jank counts and the boot phase timing. They skip with a clear reason if the traces or the `perfetto` package are missing.
- **`test_plugin_end_to_end.py`** uses `pytester` to run a *real inner pytest session* with a test that fails on its first attempt, a stable test and a broken test, with `--reruns 1`, twice. It then checks the produced `history.json`: exactly the flaky test is reported as flaky and exactly the broken test as a consistent failure. This is an integration test of the plugin, rerunfailures and the report working together.

## Step 17: `framework/__main__.py`, the command-line helper

`python -m framework <command>` runs `__main__.py`. Everything is in Python so it works on Windows too (no bash needed).
- `devices`, `info`: quick checks.
- `loop --runs N -- <pytest args>`: run the suite N times, then print the flaky report. Everything after `--` is passed to pytest.
- `all-devices`: a miniature **device farm**. One pytest process per connected device, **in parallel**, each with its own `--serial` and its own results folder (so parallel runs never write the same file), then a PASS/FAIL table.
- `perfetto`, `triage`, `report`: thin wrappers around the library.

## Step 18 (Level 2): The sample app, Espresso and JaCoCo (`sample-app/`)

A deliberately tiny Android app: one screen with a number, an **Add one** button and a **Reset** button.

- **`Counter.java`:** pure logic with no Android classes, so it can be unit-tested on the JVM in milliseconds (`CounterTest.java`, `./gradlew test`). Separating logic from UI is what makes code testable.
- **`MainActivity.java`:** wires the buttons to the counter and shows the value.
- **`CounterEspressoTest.java`:** 3 tests (starts at 0; one click shows 1; two clicks then reset shows 0). `ActivityScenarioRule` launches the activity before each test.
- **`app/build.gradle`:** `testInstrumentationRunner 'androidx.test.runner.AndroidJUnitRunner'` declares the runner; `enableAndroidTestCoverage true` turns on JaCoCo; `testOptions.animationsDisabled true` disables animations during instrumentation, the same anti-flakiness reason as the Python side.

**Bridge to Python:** `framework/instrument.py: run_instrumentation()` runs `am instrument -w -r com.annant.counter.test/androidx.test.runner.AndroidJUnitRunner` and parses the status codes. `tests/device/test_instrumentation.py` runs it as a normal pytest test (it skips if the test APK is not installed). Java tests now appear in the same report, the same history and the same CI gate.

## Step 19 (Level 2): CTS (`framework/cts.py`)

`run_module()` runs `cts-tradefed run commandAndExit cts -m <module> [-s serial]` and parses the newest `results/*/test_result.xml`. `parse_result_xml()` reads the build fingerprint, the summary (pass/failed/modules done/total), per-module counts, and every failed test with its message and stack trace. That is the input for triaging CTS failures to a layer. `ok` is true only if nothing failed **and** every module finished, because an incomplete module is not a pass.

```bash
python -m framework.cts run ~/android-cts CtsGestureTestCases --serial emulator-5554
python -m framework.cts parse ~/android-cts/results/<timestamp>/test_result.xml
python -m framework.cts triage ~/android-cts          # newest run, each failure -> a layer
```
The triage part is Step 26.

## Step 20 (Level 2): The GitHub Actions gate (`.github/workflows/ci.yml`)

**Job `unit`:** checkout → Python 3.11 → install → `pytest tests/unit` with coverage and JUnit XML → upload reports. Fast feedback, no emulator.

**Job `device`** (`needs: unit`, so it only runs if the unit job passed):
1. **Validate the Gradle wrapper** (`gradle/actions/wrapper-validation`) checks the wrapper jar against Gradle's official checksums, a supply-chain safety step.
2. **Enable KVM** so the emulator runs with hardware acceleration.
3. Install Python and Java 17.
4. **Restore the perf baseline** from the Actions cache. CI machines are fresh every time, so without this there would be no baseline to compare against.
5. **`reactivecircus/android-emulator-runner`** creates and boots an API 34 Pixel 6 emulator and runs `scripts/ci_device_tests.sh`.
6. Save the updated baseline (only if the job succeeded, so a regressed run does not become the baseline).
7. Upload `results/` as an artifact (always, especially on failure), so you can download the logs and triage of a failed CI run.

**`scripts/ci_device_tests.sh`:** builds and installs the sample app and its test APK, runs `pytest tests/device --require-device --reruns 1 --junitxml ...`, prints the flaky report, and **exits with pytest's exit code. That exit code is the gate.** A test that passes on retry is green but recorded as flaky. A test that fails both attempts, a crash or a perf regression fails the job.

## Step 21 (Level 2): git bisect (`scripts/bisect_demo.py`)

The script creates a throwaway git repository with `Counter.java` and a small `Check.java` program. It makes 20 commits and secretly changes `+ 1` into `+ 2` in commit 13. Then it runs:
```
git bisect start HEAD <first-commit>
git bisect run python oracle.py      # compiles + runs Check; exit 0 good, 1 bad, 125 skip
```
Output: `oracle runs needed: 5 (out of 20 commits)` and `first bad commit is: commit 13`. In real life the oracle is the device test suite, `git bisect run ./gradlew connectedAndroidTest`, or for an OS, "flash this build and run the failing CTS test".

## Step 22: `framework/trace_analysis.py`, turning a trace into numbers

A trace file is only useful in a CI gate if a program can read a number out of it. `open_trace()` starts Perfetto's **Trace Processor** through the `perfetto` Python package (it downloads `trace_processor_shell` the first time; set `PERFETTO_TP_BIN` to use your own copy).

**`frame_stats(trace, package)`** returns a `FrameStats`:
1. **Frame timeline first.** SQL over `actual_frame_timeline_slice` joined to the app's process. Every row is one frame with its real duration and `jank_type`. A frame counts as janky only if Perfetto's stdlib function `android_is_app_jank_type(jank_type)` says the *app* caused it, so "Buffer Stuffing" or a SurfaceFlinger miss is not blamed on the app. It also reports p50/p90/p99 frame time and a count per jank type.
2. **Fallback.** Older Android or a config without the frame timeline: use `Choreographer#doFrame` slices on the app's **main thread**; a frame longer than 16.67 ms is janky. `source` says which method was used.
3. **Where to look.** The 5 longest top-level slices on the main thread (for example a 43 ms `Choreographer#doFrame`) are listed, because that is where a human starts digging.

Two traps found on a real Android 15 boot trace:
- **Zygote's children are also called `zygote64`** for a moment after each fork. The first version reported "zygote started at 17.4 s", after the launcher. The fix: zygote and surfaceflinger only count if their **parent is `init` (pid 1)**.
- **Zygote may already be running when the trace starts.** Its start time is then simply not in the trace. Instead of guessing, the phase is reported as "already running when the trace started".

Another trap: the kernel stores only the **last 15 characters** of a process name, so `com.android.settings` may appear as `android.settings` in parts of a trace. The SQL matches by suffix as well.

**`boot_phases(trace, home_package)`** returns the time (seconds since the kernel started) at which zygote, surfaceflinger, system_server, SystemUI and the launcher first appear, when the boot animation ended, and the `boot_progress_*` events from the events log.

Verified on real public traces from the Perfetto project: a cold-start trace gives 2 frames for `com.android.systemui.people`, 1 janky ("App Deadline Missed"), longest main-thread slice 43 ms; the boot trace gives system_server at about 4.2 s, SystemUI 7.9 s and the launcher 9.0 s.

CLI: `python -m framework.trace_analysis frames <trace> <package>` and `python -m framework.trace_analysis boot <trace> [launcher-package]`.

## Step 23: Boot tracing in `test_boot_time`

The plain boot test says *that* boot got slower. The boot trace says *where*. After the 3 timed reboots, on Android 13+ with `perfetto` installed, the test:
1. `arm_boot_trace()`: pushes the config to `/data/misc/perfetto-configs/boottrace.pbtxt` and sets `persist.debug.perfetto.boottrace=1`.
2. Reboots once more and waits for boot.
3. `collect_boot_trace()`: waits until the trace file exists **and** perfetto has stopped, pulls it to `results/traces/boot.perfetto-trace`, and in a `finally` block sets the property back to 0.
4. Prints the phases and gates `boot_launcher_start_s_perfetto` against its baseline.

If the build refuses (some locked images), `arm_boot_trace` returns False and the test simply prints that boot tracing is not available; the main boot-time gate still runs.

## Step 24: `framework/ui_settings.py` + `tests/device/test_toggles_ui.py`, toggles through the UI

`test_connectivity.py` toggles radios with `svc`/`cmd`. That tests the *service*. A user taps a switch in Settings, which goes Settings app → preference controller → `WifiManager` API → Wi-Fi service. These tests drive that full path with UI Automator.

**Finding the switch** is the hard part because Settings looks different on every version and OEM skin. `find_switch()` tries, in order:
1. the checkable widget **to the right of** the label (`ui(textMatches="(?i)^(use )?wi.?fi$").right(checkable=True)`): the classic preference row;
2. the main on/off bar at the top of the page (resource id ending `:id/switch_widget`, labelled "Use Wi‑Fi");
3. the first checkable widget on the page.

`set_switch()` taps only if needed, then **re-finds** the switch until it shows the wanted state, because Settings rebuilds the row after a tap and the old handle goes stale.

**The test:**
```python
open_settings_page(adb, ui, WIFI_SETTINGS)       # am start -W -S -a android.settings.WIFI_SETTINGS
set_switch(ui, WIFI_LABEL, not was_on)          # tap
wait_until(lambda: wifi_enabled(adb) == (not was_on))   # did the SYSTEM change? (cmd wifi status)
set_switch(ui, WIFI_LABEL, was_on)              # tap back
```
The check is on the **system state**, not just the switch picture: a switch that flips but does not change Wi-Fi is exactly the bug we want to catch. A `restore_wifi` fixture puts Wi-Fi back with `svc` in teardown even if the UI part failed. The Bluetooth test is the same, with one real-world twist found on an Android 17 emulator: the `android.settings.BLUETOOTH_SETTINGS` intent no longer opens the Bluetooth page. Since Android 15 it opens **Connected devices**, which has no switch at all (the first run failed with "no switch found"). `open_bluetooth_page()` therefore first looks for a switch for 3 seconds (Android 14 and older), and if there is none it taps **Connection preferences → Bluetooth**, the same path a user takes, scrolling if needed. When no switch is found, the error now lists the texts visible on screen, so a failure on an unknown layout explains itself. The test skips only if the device has no Bluetooth feature.

Interview point: this is a typical OS-testing lesson. Intents, layouts and labels change between Android versions, so a UI test needs fallbacks per version and good diagnostics, and the result must always be checked at the system level.

## Step 25: Dropbox evidence in `tests/device/conftest.py`

At the start of every test the `device_logs` fixture records the device time (`date '+%Y-%m-%d %H:%M:%S'`). On failure, `collect_failure_evidence()` additionally runs `dumpsys dropbox --print <today>`, keeps the entries written since that time, and saves them as `dropbox.txt` next to the logcat. The triage step routes any file whose name contains "dropbox" to `triage_dropbox()` (Step 12), and duplicates (the same crash in logcat and dropbox) are merged. This makes triage work on locked user builds where tombstones and dmesg are unreadable, which is exactly the situation on a Google Play emulator image.

## Step 26: CTS failure triage (`framework/cts.py`)

`classify_failure()` looks at one failed CTS test (message + stack trace) and picks a layer. Order matters:
1. The test **process crashed** ("Instrumentation run failed due to 'Process crashed.'") and device logs exist → run the tradefed logs (`android-cts/logs/<same timestamp>/`, gzipped) through `framework.triage` and use its answer.
2. `DeadSystemException` / `DeadObjectException` → **FRAMEWORK** (system_server died under the test).
3. HAL hints: `android.hardware.`, `vendor.`, `ServiceSpecificException`, `HwBinder`, `/vendor/` → **HAL**. Checked before the framework rule because a HAL error reaches the test *through* a framework API.
4. SELinux / sepolicy hints → **SELINUX**; `/proc`, `/sys`, `CONFIG_*`, seccomp → **KERNEL**.
5. The first stack frame that is not JUnit, not the test harness and not the CTS test itself: inside `android.*`/`com.android.internal.*`/`com.android.server.*` → **FRAMEWORK**, otherwise **APP**.
6. Otherwise **UNKNOWN**: a plain assertion. The device returned a value CTS did not expect, and only reading the test tells you which layer is wrong.

`python -m framework.cts triage <xml | results dir | android-cts dir>` prints the parsed result, then "Failure triage by layer: HAL=1, UNKNOWN=2" and one line per failure with the reason. `run` does the same after running a module, and extra tradefed options can be passed after `--`.

---

# Part 5: Running it

## 5.1 One-time setup

**All systems:**
1. Install **Python 3.10+** (python.org; on Windows tick "Add python.exe to PATH").
2. Install **Android Studio** (developer.android.com/studio). On first start, let it install the SDK.
3. In Android Studio: *Device Manager → Create Virtual Device → Pixel 6 → system image API 34 "Google APIs" → Finish*.
4. Put `adb` on your PATH. The SDK location is shown in *Settings → Languages & Frameworks → Android SDK*:
   - **Windows:** `%LOCALAPPDATA%\Android\Sdk\platform-tools`. Add it via *Edit the system environment variables → Environment Variables → Path → New*, then open a new terminal.
   - **macOS:** add `export PATH="$HOME/Library/Android/sdk/platform-tools:$PATH"` to `~/.zshrc`.
   - **Linux:** add `export PATH="$HOME/Android/Sdk/platform-tools:$PATH"` to `~/.bashrc`.

   Or skip PATH and set `ADB` to the full path of the adb binary.

**The project:**
```bash
cd android-test-framework
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**A real phone instead of (or as well as) the emulator:** *Settings → About phone → tap "Build number" 7 times* (this enables Developer options), then *Developer options → USB debugging ON*. Connect the cable and tap **Allow** on the phone.

## 5.2 The run sequence (do it in this order the first time)

```bash
python scripts/fetch_test_traces.py         # 0. once: sample traces for the unit tests
pytest tests/unit -v                        # 1. framework logic: expect 92 passed, no device needed
python -m framework devices                 # 2. expect: emulator-5554  device  ...
python -m framework info                    # 3. build fingerprint, model, version, patch
pytest tests/device -v --reruns 1           # 4. the device suite
pytest tests/device/test_demo_failures.py --run-demo-failures -v   # 5. see triage in action
python -m framework loop --runs 5           # 6. 5 runs -> flaky report
pytest tests/device -v --run-slow -k boot   # 7. boot time (3 reboots, a few minutes)
python -m framework perfetto trace.perfetto-trace   # 8. open trace at ui.perfetto.dev
pytest tests/unit --cov=framework --cov-report=term-missing   # 9. coverage
python scripts/bisect_demo.py               # 10. git bisect demo
```

On first use, uiautomator2 installs its helper app on the device automatically (a few seconds). Older guides mention `python -m uiautomator2 init`; current versions (3.x) do not need it.

**What a healthy device run looks like (shape):**
```
tests/device/test_battery.py::test_battery_level_in_range PASSED
...
tests/device/test_connectivity.py::test_bluetooth_toggle PASSED   (or SKIPPED on images without Bluetooth)
tests/device/test_instrumentation.py::test_espresso_suite SKIPPED (com.annant.counter.test not installed ...)
tests/device/test_perf.py::test_settings_scroll_jank PASSED
...
========================= device under test =========================
emulator-5554: sdk_gphone64_x86_64 (emulator) | Android 14 (API 34) | patch 2023-09-05 | userdebug
fingerprint: google/sdk_gphone64_x86_64/...
=========================== performance ============================
settings_scroll_jank_pct = 7.31% (no baseline yet - recorded as the first sample)
```

**What a failure looks like (from the demo):**
```
=========== failure triage (first guess - verify in the saved logs) ============
tests/device/test_demo_failures.py::test_demo_app_crash_is_triaged_as_app
    layer   : APP
    evidence: APP (app_crash in com.android.settings) - evidence: ... E AndroidRuntime: FATAL EXCEPTION: main
    logs    : results/failures/test_demo_failures.py__test_demo_app_crash_is_triaged_as_app
```

## 5.3 Running the Level 2 parts

**Espresso (needs Android Studio's SDK and JDK):**
```bash
cd sample-app
./gradlew test                                  # JVM unit tests (Windows: gradlew.bat test)
./gradlew connectedAndroidTest                  # 3 Espresso tests on the running emulator
./gradlew createDebugCoverageReport             # + JaCoCo report in app/build/reports/coverage/
./gradlew installDebug installDebugAndroidTest  # install only, then:
cd .. && pytest tests/device/test_instrumentation.py -v   # run them from Python
```
If `./gradlew` cannot find the SDK, open `sample-app` once in Android Studio (*File → Open*). Studio writes `local.properties` with `sdk.dir=...`.

**CTS:** download the CTS package for your emulator's Android version from source.android.com/docs/compatibility/cts/downloads (about 1 GB), unzip it, then:
```bash
python -m framework.cts run /path/to/android-cts CtsGestureTestCases --serial emulator-5554
```

**CI:** create a GitHub repository, push this folder, and open the *Actions* tab. The workflow runs on every push.

## 5.4 Finishing the résumé items on your own machine (Arch / Omarchy)

These are the steps that need *your* computer: an emulator, the Android SDK, a GitHub account. Do them in order. Each one says what to expect.

**0. Update the project and install the new Python package**
```bash
cd ~/android-test-framework && source .venv/bin/activate
pip install -r requirements.txt
python scripts/fetch_test_traces.py
pytest tests/unit -q                      # expect: 92 passed
```

**1. New device tests: UI toggles + Perfetto jank** (emulator running)
```bash
pytest tests/device -v -k "toggle or perfetto"
```
Expect two toggle tests PASSED (Bluetooth may SKIP on images without it) and a Perfetto line in the performance summary. The trace is saved in `results/traces/`; drag it into ui.perfetto.dev to see it. Tip: set the emulator's *Graphics* to *Hardware* in Device Manager → Edit → Advanced, otherwise software rendering makes almost every frame janky.

**2. Boot time + boot trace** (4 reboots, about 5 minutes)
```bash
pytest tests/device -v --run-slow -k boot -s
```
`-s` shows the printed boot phases.

**3. Espresso (Java)**
```bash
sudo pacman -S --needed jdk17-openjdk
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk
cd sample-app
echo "sdk.dir=$HOME/Android/Sdk" > local.properties
./gradlew connectedAndroidTest            # expect: 3 tests, BUILD SUCCESSFUL
./gradlew installDebug installDebugAndroidTest
cd .. && pytest tests/device/test_instrumentation.py -v
```

**4. CTS on the emulator**
Download the CTS zip for your emulator's Android version (`python -m framework info` shows it) and `x86_64` from source.android.com/docs/compatibility/cts/downloads, unzip it to `~/android-cts`, then:
```bash
python -m framework.cts run ~/android-cts CtsGestureTestCases --serial emulator-5554
python -m framework.cts triage ~/android-cts
```
If no CTS build matches a brand-new Android version yet, create an emulator with an older image (for example API 34) for this step.

**5. GitHub Actions gate**
Create an empty repository on github.com, then push (Part 5.5). Open the *Actions* tab: the `unit` job then the `device` job (emulator) run on every push. Check `git status` first: `results/` must not be committed.

**6. git bisect** — already done by `python scripts/bisect_demo.py`.

## 5.5 Publishing to GitHub

```bash
git init
git add .
git commit -m "Android test automation framework"
git branch -M main
git remote add origin https://github.com/<your-username>/android-test-framework.git
git push -u origin main
```
`results/` is git-ignored on purpose, so check `git status` before committing and make sure no real device logs slip in.

---

# Part 6: Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| All device tests SKIPPED: "Could not run 'adb'" | adb not installed or not on PATH | Part 5.1 step 4, or set `ADB=/full/path/to/adb` |
| SKIPPED: "No Android device/emulator found" | emulator not started | start it in Device Manager, then check `adb devices` |
| `unauthorized` in `adb devices` | phone has not trusted this computer | tap **Allow** on the phone; if no prompt: `adb kill-server`, reconnect |
| "2 devices connected ... Pick one with --serial" | phone and emulator both connected | `pytest ... --serial emulator-5554` or `python -m framework all-devices` |
| UI tests fail to connect | uiautomator2 helper not installed or stuck | re-run (it reinstalls); or `adb uninstall com.github.uiautomator`, then re-run |
| "'Network & internet' not found" | different wording on your build or OEM | check the real text on screen and extend the `NETWORK_ITEM` regex in `test_settings_ui.py` |
| Home test fails | a dialog ("System UI isn't responding", a setup wizard) is on top | dismiss it manually once. Note that a stuck System UI is itself a real bug |
| Airplane test SKIPPED | Android 10 or older | expected: `cmd connectivity airplane-mode` needs Android 11+ |
| Crash check fails a passing test | a preinstalled app crashed in the background | read `results/failures/<test>/triage.txt`; if it is not related, add `--crash-ignore <package>` |
| Jank test "REGRESSION" right after the warm-up | emulator rendering is noisy (software rendering: p50 frame time above 16 ms) | run it a few times so the baseline settles, or raise `--perf-tolerance`. Real phones are much more stable |
| `dmesg.txt` / tombstones say "needs root" | user or Google Play build | use a "Google APIs" emulator image and `adb root` |
| Perfetto fails on Android 9/10 | tracing daemon off | handled automatically (`setprop persist.traced.enable 1`); on older versions Perfetto does not exist |
| Perfetto test SKIPPED "pip install perfetto" | Python package missing | `pip install -r requirements.txt` |
| Trace analysis hangs or fails on first use | `perfetto` downloads `trace_processor_shell` once from get.perfetto.dev | allow the download, or download the binary yourself and `export PERFETTO_TP_BIN=/path/to/trace_processor_shell` |
| Perfetto jank says `source=none` | the app drew no frames during the trace (screen off, wrong package) | keep the screen on; check `trace_analysis frames` with the right package; open the trace at ui.perfetto.dev |
| "boot tracing not available" in the boot test | Android 12 or older, or the build refuses the property | expected; the boot-time gate still runs |
| Toggle UI test: "no switch found" | Settings layout differs on your build | look at the screen (`python -m uiautomator2` / screenshot in `results/failures/...`) and extend `WIFI_LABEL` or `find_switch` |
| Bluetooth toggle SKIPPED | image has no Bluetooth feature | expected on old images; use an API 33+ image or a real phone |
| Espresso: every test fails with `NoSuchMethodException: android.hardware.input.InputManager.getInstance` | Espresso older than 3.7.0 calls a hidden Android method that Android 16/17 removed | use espresso-core 3.7.0+ (with runner/rules 1.7.0, ext-junit 1.3.0) and compileSdk 35; already done in `sample-app/app/build.gradle` |
| Gradle: "Downloading gradle-8.7-bin.zip failed: timeout" | slow first connection to services.gradle.org | just run the command again |
| CTS: "tradefed wrote no new test_result.xml" | device not visible, or Java missing | `adb devices` must show it; CTS needs Java 11+ (`java -version`) |
| `./gradlew`: "SDK location not found" | no `local.properties` | open `sample-app` in Android Studio once |

---

# Part 7: Interview preparation

## 7.1 The 60-second pitch

> "I built this in December to get hands-on with Android system testing. It's a pytest framework that drives a device or emulator over ADB. It has smoke tests on the build and core services, UI Automator tests through Settings, Wi-Fi and airplane-mode toggles, and battery checks, including faking low battery with dumpsys. Every test captures its own logcat. When one fails, it collects a bugreport-lite (logcat, dumpsys, dmesg, fresh tombstones, a screenshot), and a triage module labels the likely layer from the log signatures: app crash, ANR, system_server, HAL tombstone, kernel or SELinux, with the evidence line. It measures jank with gfxinfo and boot time as the median of three reboots, and gates both against a per-device-model baseline. Failed tests are retried once, and a run history flags flaky tests separately from real regressions. The Level 2 pieces are a Java Espresso app called from the Python runner, a CTS result parser, a GitHub Actions emulator gate, and a git bisect demo. The framework logic itself is covered by 92 unit tests against a fake adb and real public Perfetto traces."

Then **stop talking** and let them pick what to dig into.

## 7.2 Deep-dive questions and strong answers

**Q: Walk me through what happens when a test fails.**
The autouse `device_logs` fixture sees `rep_call.failed` in its teardown. It saves logcat, runs `dumpsys activity`, tails `dmesg`, lists tombstones and keeps only those modified after the test started (by device clock), and takes a screenshot. Then `triage()` scans all of it, de-duplicates, sorts by layer priority and writes `triage.txt`. The plugin prints a triage section at the end. With `--reruns 1` the test runs again, and the evidence of attempt 1 is kept in its own `__attempt` folder.

**Q: How does triage decide the layer? Can it be wrong?**
Pattern rules on known signatures: `FATAL EXCEPTION` plus the `Process:` line for an app, `FATAL EXCEPTION IN SYSTEM PROCESS` or the Watchdog for the framework, `Fatal signal` or a tombstone header where the process name decides HAL (`android.hardware.*`, `vendor.*`, `/vendor/`) vs framework daemon vs app, kernel Oops/panic, and `avc: denied`. When several appear, the deepest layer wins because the higher ones are usually symptoms, for example HAL crash → camera app crash. Yes, it can be wrong: an unrelated crash in the same window, or a functional bug with no crash. It is a first guess that saves a human time, not a verdict, and it says UNKNOWN when there is no signature.

**Q: Why uiautomator2 and not Appium?**
For Android-only system UI it is lighter and faster. Appium adds a WebDriver server layer I don't need here. If the team needed cross-platform tests, Appium would make sense.

**Q: UI Automator vs Espresso?**
UI Automator works across apps and on system UI from outside the process; it is what you need for Settings or notifications. Espresso runs inside your own app's process and synchronizes automatically with the main thread, so it is faster and less flaky, but only for your own app. I use both: UI Automator for system flows, Espresso for the sample app.

**Q: Why disable animations?**
They add timing randomness: elements move or appear late. That is one of the top causes of flaky UI tests. I save the original values and restore them at the end.

**Q: How do you handle flakiness?**
Prevention first: explicit waits instead of sleeps, animations off, state restored in teardown, regex text matching. Then detection: `--reruns 1`, and every attempt is recorded in `history.json`. A test is flaky if on the same build it both passed and failed. I separate that from a regression: fails on every run of build B but passed on build A. Retries never hide anything because recovered tests are reported.

**Q: Why the median of 3 boots?**
Boot time is noisy. One slow boot (background dexopt, an update, an I/O hiccup) would skew a mean. The median ignores a single outlier.

**Q: How did you make boot-time measurement correct?**
After `adb reboot` returns, the device can still report `sys.boot_completed=1` because it has not gone down yet. I first wait until it is *not* booted, then until it is booted again. Otherwise you can measure 0.1 s. There is a unit test for exactly that sequence.

**Q: How does the perf gate avoid false alarms?**
It collects 3 warm-up samples before gating at all, then the baseline is the median of the last 5 *passing* samples on the *same device model*. I added the warm-up after my emulator's first Perfetto jank sample came out at a lucky 17% and every normal run after it (36–41%) failed the gate. The limit is baseline × 1.2, but at least baseline + a minimum slack, so tiny baselines do not fail on noise. Failed samples never enter the baseline, so a regression cannot become the new normal.

**Q: Does Bluetooth work on an emulator?**
On recent images, yes: there is a virtual controller, so the toggle test runs. On older images without the feature the test skips with the reason. A skip with a reason is honest; a fake pass would be a lie in the report. Real pairing and RF behaviour still need real hardware, which is why device farms exist.

**Q: Why test Wi-Fi through the Settings UI when `svc wifi disable` exists?**
They test different things. `svc` goes straight to the Wi-Fi service, so it tests the service. Tapping the Settings switch tests the whole path a user takes: the Settings app, its preference controller, the framework API and the service. A broken switch in Settings would pass the `svc` test. The UI test checks the system state with `cmd wifi status` after the tap, so it verifies what really happened, not just how the switch looks.

**Q: How do you get a jank number from a Perfetto trace?**
I query the trace with Trace Processor SQL: the frame timeline table `actual_frame_timeline_slice` for the app's process, and count frames whose jank type is an app jank (Perfetto's own `android_is_app_jank_type()`), so "Buffer Stuffing" and compositor-side jank are not blamed on the app. On older Android without the frame timeline, I fall back to `Choreographer#doFrame` slices on the main thread longer than one 16.7 ms frame. The trace also lists the longest main-thread slices, which is the first place to look for the cause.

**Q: How do you see which part of boot got slower?**
Boot tracing: Android 13+ starts a Perfetto trace during boot if `persist.debug.perfetto.boottrace` is set. From the trace I take the first timestamp of zygote, system_server, SystemUI and the launcher, plus the `boot_progress_*` events. If boot time regresses by 2 s and the jump is between zygote and system_server, that points at the framework; if it is before zygote, at init, the kernel or vendor services.

**Q: Where do you get crash evidence on a locked user build?**
`dumpsys dropbox`. Tombstones and dmesg need root, but DropBoxManager keeps every app crash, ANR, system_server crash, watchdog and tombstone, readable by adb shell. I filter to entries written during the test and triage them by tag.

**Q: How would this scale to many devices?**
Everything goes through `Adb(serial)`, so devices are independent. `python -m framework all-devices` already runs one pytest process per device in parallel with separate results folders. At scale I would move to a proper farm: a device pool with health checks, sharding the suite across devices, a central results database instead of JSON, and dashboards per build.

**Q: How do you test the test framework itself?**
92 unit tests with dependency injection: `Adb` takes a `runner` function, and the tests pass a fake that returns canned device output and records the exact commands. Plus an integration test that runs a real inner pytest session with a flaky test and `--reruns` and checks the history and flaky report. The unit job runs first in CI.

**Q: What is a tombstone? An ANR? Where are they?**
A tombstone is the crash report of a native process (signal, registers, backtrace, memory map) in `/data/tombstones`, written by `crash_dump`/`tombstoned`. An ANR is when the app's main thread doesn't respond in time (about 5 s for input); traces of all threads go to `/data/anr`. Both need root to read directly, or you can get them via `adb bugreport`.

**Q: What are CTS and VTS, and how would you triage a CTS failure?**
CTS checks that the device behaves like Android: API behaviour, permissions, security. VTS checks the vendor interface: HALs and the kernel. To triage, read the failing test and its stack in `test_result.xml`, re-run just that test with `-t`, collect logcat around it, and check whether it is an app-level expectation, a framework behaviour, a HAL returning wrong data, or a kernel config. My `python -m framework.cts triage` does the first pass automatically: HAL hints in the error (`android.hardware.*`, `ServiceSpecificException`) → HAL; `DeadSystemException` → framework; the first stack frame outside the test and JUnit inside `android.*` → framework; a crashed test process → run the tradefed logcat through the log triage. A plain assertion stays UNKNOWN, because only a human reading the test can say which layer is wrong. Then compare against the last passing build and bisect if it is a regression.

**Q: How does git bisect work, and how would you use it on an OS?**
Binary search over commits: mark good and bad, test the midpoint, repeat. It takes about log₂(N) steps, so 5 for 20 commits, as my demo shows. `git bisect run` automates it with a script whose exit code means good, bad or skip (125). For an OS the script builds or flashes the build and runs the one failing test. Builds are expensive, so you bisect over prebuilt CI builds first, then commits within the range.

**Q: What is Perfetto and what would you look for?**
A system-wide tracer: scheduling, CPU frequency, and per-frame atrace markers. For jank I would look at the main thread and RenderThread during the scroll: long `Choreographer#doFrame` slices, the main thread being descheduled or blocked on Binder or I/O, or CPU frequency staying low.

**Q: What would you add for Ai+?**
Run across every Ai+ model in parallel. OTA update and rollback tests (install, reboot, verify the version, roll back). Battery-drain and thermal soak runs on real hardware (`dumpsys batterystats`, thermal zones). CTS and VTS in the nightly pipeline with automatic triage. Monthly-patch regression comparisons, with results in a dashboard keyed by fingerprint.

**Q: Unit vs integration vs system test, from your project?**
Unit: `test_triage.py` (one function with fake inputs). Integration: `test_plugin_end_to_end.py` (pytest, my plugin, rerunfailures and the history working together). System: `tests/device` against a real emulator.

**Q: What does your coverage number mean?**
The 72% is line coverage of the Python framework by the unit tests. It says nothing about Android OS coverage. The uncovered parts are mainly device-only paths (reboot loops, the CLI subprocess runner, Perfetto pull), and the device suite exercises those. For the app, JaCoCo measures Java coverage from the Espresso tests.

## 7.3 How the project maps to the job description

| Job description line | Where it is in the project |
|---|---|
| "triage failures down to the responsible framework or HAL layer" | `framework/triage.py`, the evidence pipeline in `tests/device/conftest.py` |
| "test automation in Python/Java ... ADB, UI Automator, Espresso and instrumentation" | `framework/adb.py`, `test_settings_ui.py`, `sample-app/`, `framework/instrument.py` |
| "integrate suites into CI/CD ... with device farms" | `.github/workflows/ci.yml`, `python -m framework all-devices` |
| "boot-time and jank measurement (Perfetto)" | `framework/perf.py`, `tests/device/test_perf.py` |
| "battery drain and thermal profiling" | `test_battery.py` (state, faking, temperature sanity) is the starting point; soak runs are the next step |
| "regression analysis ... bisect failures to specific commits" | `report.py` (flaky vs consistent failures), `scripts/bisect_demo.py` |
| "Define quality metrics and release-gate criteria" | perf baseline + tolerance + slack, rerun policy, `--require-device` in CI |
| "testing theory: unit vs integration vs system, flakiness control, coverage" | Part 2.4; `tests/unit` vs `tests/device`; reruns + history; coverage.py + JaCoCo |
| "ADB, shell scripting and Linux" | the whole project; `scripts/ci_device_tests.sh` |
| "Exposure to CTS/VTS" | `framework/cts.py` |
| "Familiarity with Perfetto/simpleperf or crash analysis" | Perfetto capture; tombstone/ANR/crash signature analysis in triage |

## 7.4 Be honest about status

Interviewers respect a clear "done vs next" far more than overclaiming. Fill this table in yourself **after** you run each item on your own machine, and only claim what you have seen working:

| Item | Verified where | Your result |
|---|---|---|
| 92 unit tests of the framework logic (incl. 2 real Perfetto traces) | ran green when the project was built | run `pytest tests/unit` |
| Device suite fixtures, evidence, dropbox, triage, crash check, history | ran green against a scripted fake adb when built | |
| Device suite on a real emulator | 17 passed / 6 skipped on Android 17 emulator (before the additions) | re-run |
| UI Automator Wi-Fi / Bluetooth toggles through Settings | **you must run it** | |
| Jank (gfxinfo + Perfetto) and boot time + boot trace on your emulator | **you must run it** | |
| Flaky report after 5 runs | **you must run it** | |
| Espresso app build and `connectedAndroidTest` | needs Android SDK: **you must run it** | |
| CTS module run | needs the CTS download: **you must run it** (or say it is next) | |
| GitHub Actions emulator job | **push and watch the Actions tab** | |
| git bisect demo | ran green when built (5 oracle runs, found commit 13) | |

If a part does not work on your setup and you run out of time, say: *"This part is written; I haven't validated it end-to-end yet. That's my next step."* That is a perfectly good answer.

## 7.5 Things to have open during the interview

1. The repository on GitHub with this README.
2. A terminal where `pytest tests/unit -v` runs green in 3 seconds.
3. A saved `results/failures/.../triage.txt` from the demo failure.
4. `python -m framework triage tests/unit/data/hal_tombstone.log`: shows the HAL root cause beating the app-crash symptom.
5. A Perfetto trace opened at ui.perfetto.dev.

---

# Part 8: Glossary

| Term | Meaning |
|---|---|
| **ADB** | Android Debug Bridge: client, server and on-device daemon (adbd) for controlling devices |
| **adbd** | the daemon on the device that executes adb commands |
| **ANR** | Application Not Responding: the main thread was blocked too long |
| **AOSP** | Android Open Source Project: the open-source base of Android |
| **API level / SDK int** | number of an Android version (34 = Android 14) |
| **AVD** | Android Virtual Device: an emulator configuration |
| **Baseline** | reference value a new measurement is compared against |
| **Binder** | Android's inter-process communication mechanism |
| **Bisect** | binary search over commits to find the first bad one |
| **Build fingerprint** | unique ID of an exact OS build (`ro.build.fingerprint`) |
| **CI / CD** | Continuous Integration / Delivery: automatic build and test on every change |
| **CTS / VTS / GTS** | Compatibility / Vendor / Google mobile services Test Suites |
| **dumpsys** | command that prints a system service's internal state |
| **Emulator** | virtual Android device running on your computer (QEMU-based) |
| **Espresso** | in-process UI test framework for your own app, with automatic synchronization |
| **Fixture** | pytest setup/teardown function a test requests by name |
| **Flaky test** | passes and fails on the same code and build |
| **gfxinfo** | rendering statistics of an app (frames, jank, percentiles) |
| **HAL** | Hardware Abstraction Layer: vendor implementation of a standard hardware interface |
| **Hook** | function pytest calls at a fixed moment; plugins implement hooks |
| **Instrumentation** | Android mechanism to run test code inside an app's process (`am instrument`) |
| **JaCoCo** | Java code coverage tool |
| **Jank** | visible stutter: frames that missed their deadline (16.67 ms at 60 Hz) |
| **JUnit XML** | standard test-result file format CI systems understand |
| **Kernel panic** | fatal kernel error; the device reboots |
| **KVM** | Linux hardware virtualization; makes emulators fast |
| **logcat** | Android's system log and the tool to read it |
| **Marker** | pytest label on a test (`@pytest.mark.slow`) |
| **Median** | middle value of sorted samples; robust to outliers |
| **Perfetto** | Android system-wide tracing tool |
| **Percentile (p90)** | value below which 90% of samples fall |
| **Property (getprop)** | system key/value setting (`ro.*` read-only, `sys.*` runtime) |
| **Regression** | something that worked (or was fast) and now does not |
| **Regression gate** | automatic check that blocks a build when it regresses |
| **Rerun / retry** | running a failed test again to tell flaky from broken |
| **SELinux / avc denied** | kernel access control / a blocked access it logged |
| **Serial** | ID of a device for `adb -s` |
| **Smoke test** | fast check that the basics work |
| **system_server** | the main framework process hosting system services |
| **Tombstone** | crash report of a native process (`/data/tombstones`) |
| **Trade Federation** | test harness that runs CTS/VTS |
| **Treble** | Android 8+ architecture separating vendor HALs from the framework |
| **UI Automator** | cross-app UI testing framework; **uiautomator2** is its Python client |
| **userdebug / user / eng** | build types: debuggable with root / customer / developer |
| **Watchdog** | system_server thread that restarts Android if core services hang |
