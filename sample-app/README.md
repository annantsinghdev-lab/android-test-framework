# Counter sample app (Espresso + JaCoCo + git bisect target)

A one-screen Android app (a number, "Add one", "Reset") that exists only to be tested.

| Command (run inside `sample-app/`) | What it does |
|---|---|
| `./gradlew test` | JVM unit tests (`CounterTest`), no device needed |
| `./gradlew connectedAndroidTest` | Builds both APKs, installs them, runs the 3 Espresso tests on the connected device |
| `./gradlew installDebug installDebugAndroidTest` | Only installs the app + test APK (then the Python suite can run them via `am instrument`) |
| `./gradlew createDebugCoverageReport` | Espresso run with JaCoCo coverage -> `app/build/reports/coverage/androidTest/debug/` |

On Windows use `gradlew.bat` instead of `./gradlew`.

Needs: JDK 17+ and the Android SDK. The easiest way to get both is Android Studio
(File > Open > this `sample-app` folder; Studio writes `local.properties` with your SDK path).
