#!/usr/bin/env bash
# Runs inside the emulator-runner step (the emulator is already booted).
# The exit code of this script decides whether the CI gate passes.
set -euo pipefail

adb devices
mkdir -p results

# A slow CI emulator can show "app isn't responding" dialogs, which take window
# focus and block every UI test. Hide the dialogs only: crashes and ANRs are still
# written to logcat and dropbox, where the crash check and triage read them.
adb shell settings put global hide_error_dialogs 1

# 1. Build and install the sample app + its Espresso test APK.
#    Maven Central sometimes answers 429 (rate limit) on shared CI machines, so
#    try up to 3 times before failing.
for attempt in 1 2 3; do
  if (cd sample-app && ./gradlew --no-daemon installDebug installDebugAndroidTest); then
    break
  fi
  if [ "$attempt" -eq 3 ]; then
    echo "Sample app build failed 3 times" >&2
    exit 1
  fi
  sleep $((attempt * 30))
done

# Start from the home screen, and log which window has focus in case tests fail.
adb shell input keyevent KEYCODE_HOME
adb shell dumpsys window | grep mCurrentFocus || true

# 2. Run the device suite.
#    --reruns 1      : a test that fails then passes is FLAKY -> reported, does not block
#    --require-device: no device = error (never a silent green build)
#    Crashes of the Google apps that ship in the image are not ours to fix:
status=0
pytest tests/device -v \
  --require-device \
  --reruns 1 \
  --results-dir results \
  --junitxml results/device-report.xml \
  --crash-ignore com.google.android.gms,com.google.android.apps.messaging \
  || status=$?

# 3. Flaky report (informational).
python -m framework.report --history results/history.json || true

exit $status
