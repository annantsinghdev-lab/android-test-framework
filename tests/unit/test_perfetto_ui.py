"""Perfetto capture commands, trace config, Settings-switch helpers and (if the
perfetto package + sample traces are present) real trace analysis."""
import importlib.util
import os
from pathlib import Path

import pytest

from framework import perf, ui_settings
from framework.adb import Adb
from tests.unit.fakes import FakeRunner

TRACES = Path(__file__).parent / "data" / "traces"


def test_trace_config_has_frame_timeline_and_duration():
    cfg = perf.trace_config(5000)
    assert 'name: "android.surfaceflinger.frametimeline"' in cfg
    assert "duration_ms: 5000" in cfg
    assert 'atrace_categories: "gfx"' in cfg
    assert cfg.count("{") == cfg.count("}")


def test_capture_perfetto_command_sequence(tmp_path):
    out = tmp_path / "t.perfetto-trace"

    def fake_pull():
        out.write_bytes(b"\x0a\x00trace")
        return ""

    runner = FakeRunner({f"pull {perf.PERFETTO_REMOTE} {out}": fake_pull})
    perf.capture_perfetto(Adb("emulator-5554", runner=runner, adb_path="adb"), out, duration_s=3, sdk=34)
    calls = runner.calls
    assert calls[0].startswith("push ") and calls[0].endswith(perf.CONFIG_REMOTE)
    assert f"shell cat {perf.CONFIG_REMOTE} | perfetto --txt -c - -o {perf.PERFETTO_REMOTE}" in calls
    assert out.read_bytes().endswith(b"trace")
    assert calls[-1].startswith("shell rm -f")


def test_boot_trace_is_armed_and_disarmed(tmp_path):
    runner = FakeRunner({"shell getprop persist.debug.perfetto.boottrace": "1",
                         f"shell ls {perf.BOOT_TRACE_REMOTE}": perf.BOOT_TRACE_REMOTE,
                         "shell pidof perfetto": ""})
    adb = Adb("emulator-5554", runner=runner, adb_path="adb")
    assert perf.arm_boot_trace(adb)
    assert any(c.endswith(perf.BOOT_CONFIG_REMOTE) for c in runner.calls)
    local = tmp_path / "boot.perfetto-trace"
    runner.responses[f"pull {perf.BOOT_TRACE_REMOTE} {local}"] = lambda: local.write_bytes(b"x") and ""
    assert perf.collect_boot_trace(adb, local) == local
    assert runner.calls[-1] == "shell setprop persist.debug.perfetto.boottrace 0"


# ------------------------------------------------------------ fake UI ------
class FakeObj:
    def __init__(self, screen, kind):
        self.screen, self.kind = screen, kind

    @property
    def exists(self):
        return self.kind in self.screen.present

    def __len__(self):
        return 1 if self.exists else 0

    def right(self, **kw):
        return FakeObj(self.screen, "beside") if "beside" in self.screen.present else None

    @property
    def info(self):
        return {"checked": self.screen.on}

    def click(self):
        self.screen.clicks += 1
        self.screen.on = not self.screen.on


class FakeScreen:
    def __init__(self, present, on):
        self.present, self.on, self.clicks = set(present), on, 0

    def __call__(self, **kw):
        if "textMatches" in kw:
            return FakeObj(self, "label")
        if "resourceIdMatches" in kw:
            return FakeObj(self, "main")
        return FakeObj(self, "any")


@pytest.mark.parametrize("layout", [{"label", "beside"}, {"main"}, {"any"}])
def test_set_switch_finds_switch_in_each_layout(layout):
    screen = FakeScreen(layout, on=True)
    assert ui_settings.set_switch(screen, ui_settings.WIFI_LABEL, False, timeout=2)
    assert screen.on is False and screen.clicks == 1
    assert not ui_settings.set_switch(screen, ui_settings.WIFI_LABEL, False, timeout=2)   # already off
    assert screen.clicks == 1


def test_switch_state_none_when_no_switch(monkeypatch):
    monkeypatch.setattr(ui_settings, "find_switch",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("none")))
    assert ui_settings.switch_state(FakeScreen(set(), True), ui_settings.BLUETOOTH_LABEL) is None


def test_wifi_label_matches_non_breaking_hyphen():
    import re
    for text in ("Wi-Fi", "Wi‑Fi", "Use Wi-Fi", "WiFi"):
        assert re.match(ui_settings.WIFI_LABEL, text)


# ------------------------------------------------- real trace analysis ------
needs_tp = pytest.mark.skipif(
    importlib.util.find_spec("perfetto") is None or not TRACES.is_dir(),
    reason="needs `pip install perfetto` and `python scripts/fetch_test_traces.py`")


@needs_tp
def test_frame_stats_from_real_trace():
    from framework import trace_analysis
    stats = trace_analysis.frame_stats(TRACES / "api34_startup_cold.perfetto-trace",
                                       "com.android.systemui.people")
    assert stats.source == "frametimeline"
    assert stats.total_frames == 2 and stats.janky_frames == 1


@needs_tp
def test_boot_phases_from_real_trace():
    from framework import trace_analysis
    phases = trace_analysis.boot_phases(TRACES / "android_boot.pftrace")
    assert 3.0 < phases.phases["system_server_start"] < 6.0


# --------------------------- Android 15+ Bluetooth: navigate to the switch ---
class PagedUI:
    """Fake Settings with pages. Each page: texts on screen, and whether it has the main switch."""
    PAGES = {
        "connected": {"texts": ["Pair new device", "Connection preferences", "Bluetooth, Android Auto"]},
        "prefs": {"texts": ["Bluetooth", "Android Auto", "Printing"], "links": {"Bluetooth": "bt"}},
        "bt": {"texts": ["Use Bluetooth"], "switch": True},
    }

    def __init__(self, old_layout=False):
        self.page = "bt" if old_layout else "connected"
        self.on = True

    def dump_hierarchy(self):
        return "".join(f'<node text="{t}" />' for t in self.PAGES[self.page]["texts"])

    def __call__(self, **kw):
        return PagedObj(self, kw)


class PagedObj:
    def __init__(self, ui, kw):
        self.ui, self.kw = ui, kw

    def _match(self):
        import re
        page = self.ui.PAGES[self.ui.page]
        if "textMatches" in self.kw:
            return [t for t in page["texts"] if re.match(self.kw["textMatches"], t)]
        if "packageName" in self.kw:
            return ["settings"]
        if "resourceIdMatches" in self.kw or "checkable" in self.kw:
            return ["switch"] if page.get("switch") else []
        return []

    @property
    def exists(self):
        return bool(self._match())

    def __len__(self):
        return len(self._match())

    def wait(self, timeout=0):
        return self.exists

    def right(self, **kw):
        return None

    @property
    def info(self):
        return {"checked": self.ui.on}

    def click(self):
        [text] = self._match() if "textMatches" in self.kw else [None]
        if text == "Connection preferences":
            self.ui.page = "prefs"
        elif text and text in self.ui.PAGES[self.ui.page].get("links", {}):
            self.ui.page = self.ui.PAGES[self.ui.page]["links"][text]
        elif text is None:
            self.ui.on = not self.ui.on


@pytest.mark.parametrize("old_layout", [False, True], ids=["android15plus", "android14"])
def test_open_bluetooth_page_reaches_the_switch(old_layout):
    ui = PagedUI(old_layout)
    adb = Adb("emulator-5554", runner=FakeRunner(), adb_path="adb")
    ui_settings.open_bluetooth_page(adb, ui, timeout=2)
    assert ui.page == "bt"
    assert ui_settings.set_switch(ui, ui_settings.BLUETOOTH_LABEL, False, timeout=2) and ui.on is False


def test_no_switch_error_lists_what_is_on_screen():
    ui = PagedUI()
    with pytest.raises(TimeoutError, match="Pair new device"):
        ui_settings.find_switch(ui, ui_settings.BLUETOOTH_LABEL, timeout=1)


# ------------------- boot phases logic on a tiny fake trace (SQLite) ------
class SqliteTP:
    """Stands in for Perfetto's TraceProcessor: same SQL, tiny hand-made tables."""

    def __init__(self, processes, logs=(), trace_start=7_160_000_000):
        import sqlite3
        self.db = sqlite3.connect(":memory:")
        self.db.create_function("trace_start", 0, lambda: trace_start)
        self.db.execute("CREATE TABLE process (upid INT, pid INT, name TEXT, cmdline TEXT, "
                        "start_ts INT, end_ts INT, parent_upid INT)")
        self.db.execute("CREATE TABLE android_logs (tag TEXT, ts INT)")
        self.db.executemany("INSERT INTO process VALUES (?,?,?,?,?,?,?)", processes)
        self.db.executemany("INSERT INTO android_logs VALUES (?,?)", logs)

    def query(self, sql):
        from types import SimpleNamespace
        cur = self.db.execute(sql)
        cols = [c[0] for c in cur.description]
        return [SimpleNamespace(**dict(zip(cols, r))) for r in cur.fetchall()]


def test_boot_phases_ignore_zygote_children_and_report_already_running():
    from framework import trace_analysis
    s = 1_000_000_000
    tp = SqliteTP([
        (1, 1, "init", "/system/bin/init", None, None, None),
        (2, 300, "zygote64", "zygote64", None, None, 1),             # running before the trace began
        (3, 900, "system_server", "system_server", int(8.44 * s), None, 2),
        (4, 1500, "zygote64", "zygote64", int(17.39 * s), None, 2),   # a child forked BY zygote, later
        (5, 1200, "com.android.systemui", "com.android.systemui", int(9.82 * s), None, 2),
    ], logs=[("boot_progress_preload_start", int(7.45 * s))])
    phases = trace_analysis.boot_phases_from_tp(tp)
    assert "zygote_start" not in phases.phases                   # the 17.39 s child is NOT zygote's start
    assert phases.before_trace == ["zygote_start"]
    assert phases.phases["system_server_start"] == 8.44
    assert "already running" in phases.to_text()
