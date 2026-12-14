"""Renders `ui/index.html` in node against a fake DOM, fed with data produced by the real Python side
(`Api.init`, `Api.snapshot`, `Api.i18n`), in both languages and both layouts. Any exception in the page fails."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ultimate_overlay import i18n
from ultimate_overlay.app import Api
from ultimate_overlay.config import Config
from ultimate_overlay.health import HealthMonitor, collect
from ultimate_overlay import counter as counter_mod
from ultimate_overlay.fps import FpsMonitor, FpsReading, FpsState
from ultimate_overlay.layout import SECTIONS, Layout

ROOT = Path(__file__).resolve().parent
NODE_FALLBACK = Path(r"F:\DevTools\node-v26.14.0-win-x64\node.exe")


def find_node() -> str | None:
    env = os.environ.get("NODE")
    if env and Path(env).exists():
        return env
    found = shutil.which("node")
    if found:
        return found
    return str(NODE_FALLBACK) if NODE_FALLBACK.exists() else None


def rich_sample() -> dict:
    """Two GPUs (one hot, with every optional field), extra temperatures, process list, history."""
    return {
        "cpu": {"percent": 64.3, "cores": [74, 72, 65, 57, 72, 70], "freq_mhz": 4701, "temp_c": 71.0, "power_w": 88},
        "ram": {"percent": 99.0, "used_gb": 30.9, "total_gb": 31.1},
        "net": {"down": 2169663.7, "up": 435706.7}, "disk": {"read": 385358461.5, "write": 107033846.1},
        "top": [{"name": "game.exe", "cpu": 29.4, "ram_mb": 1982}, {"name": "python.exe", "cpu": 7.4, "ram_mb": 100}],
        "gpus": [
            {"name": "NVIDIA GeForce RTX 5070", "vendor": "NVIDIA", "percent": 52.0, "mem_used_mb": 11010,
             "mem_total_mb": 12227, "temp_c": 90, "power_w": 142, "fan_percent": 37, "temp_limit_c": 87,
             "power_limit_w": 250, "throttle": ["temp_hw", "power"], "hotspot_c": 96.0,
             "extra_temps": [{"id": "memory", "name": "memory", "temp_c": 60.0}]},
            {"name": "AMD Radeon(TM) Graphics", "vendor": "AMD", "percent": 0.0, "mem_used_mb": 45,
             "mem_total_mb": 485, "temp_c": None, "power_w": None, "fan_percent": None},
        ],
        "temps": [{"id": "cpu", "name": "CPU", "temp_c": 71.0}],
        "hwinfo": True,
        "history": {"cpu": [10, 20, 30], "gpu": [5, 50, 40], "ram": [70, 71, 72]},
    }


def minimal_sample() -> dict:
    return {"cpu": {"percent": 1.0, "cores": [], "freq_mhz": None, "temp_c": None},
            "ram": {"percent": 1.0, "used_gb": 1, "total_gb": 2}, "net": {"down": 0, "up": 0},
            "disk": {"read": 0, "write": 0}, "top": [], "gpus": [], "history": {"cpu": [], "gpu": [], "ram": []}}


def real_sample() -> dict | None:
    try:
        from ultimate_overlay.sensors import Sampler

        return Sampler(1000, 4, False, 10).sample_once()
    except Exception:  # noqa: BLE001 - not Windows / no sensors: the synthetic ones still run
        return None


class FakeSampler:
    def __init__(self, sample: dict) -> None:
        self.sample = sample

    def latest(self) -> dict:
        return self.sample


class FakePoller:
    def __init__(self, jarvis: dict | None) -> None:
        self.jarvis = jarvis

    def state(self) -> dict:
        media = {"available": True, "app": "Player", "title": "Song <b>", "artist": "Artist", "playing": True,
                 "position": 40.2, "duration": 75.5, "can_next": True, "can_prev": False, "thumb": None}
        return {"media": media, "volume": {"level": 42, "muted": False}, "jarvis": self.jarvis}


class FakeController:
    banner = None
    failed_hotkeys: list[str] = []

    def __init__(self, lang: str, mode: str, monitor: HealthMonitor, cfg: Config) -> None:
        self.layout = Layout(mode=mode)
        self._lang = lang
        self.monitor = monitor
        self.cfg = cfg
        self.sample: dict = {}
        self.fps = FpsState("ok", FpsReading(142.0, 71.0, 58.0, True, ("dlss", "lsfg")))
        self.counter = counter_mod.CounterManager(cfg, self.layout, lambda: self.sample, SimpleNamespace(watch_interval=0.0),
                                                  monitor=FpsMonitor("none.exe", runner=lambda args: None))

    def counter_info(self) -> dict:
        return self.counter.info()

    def counter_payload(self, shift: int = 1) -> dict:
        fps = self.fps if shift else FpsState("ok", FpsReading(143.0, 72.0, 59.0, True, ("dlss", "lsfg")))
        return counter_mod.payload(self.counter.settings(), fps, self.sample, "14:32")

    def language_setting(self) -> str:
        return self._lang

    def health_snapshot(self) -> dict:
        return self.monitor.snapshot()


def build_cases() -> list[dict]:
    cfg = Config()
    cfg.jarvis.enabled = True
    samples = {"rich": rich_sample(), "minimal": minimal_sample()}
    real = real_sample()
    if real is not None:
        samples["real"] = real
    jarvis = {"running": True, "mode": "full", "llm_ok": True, "switching": False, "muted": False, "vision": True}
    cases: list[dict] = []
    for lang in ("en", "cs"):
        other = "cs" if lang == "en" else "en"
        for name, sample in samples.items():
            i18n.load(lang)
            monitor = HealthMonitor(0.0)
            checks, missing = collect(sample, cfg.alerts)
            monitor.update(checks, time.monotonic(), missing)
            monitor.update(checks, time.monotonic() + 1, missing)
            for layout, section in [("panel", None)] + [("sections", s) for s in (*SECTIONS, "counter")]:
                i18n.load(lang)
                ctl = FakeController(lang, layout, monitor, cfg)
                ctl.sample = sample
                ctl.counter.cfg.counter.items = list(counter_mod.ITEMS)  # every item rendered
                api = Api(cfg, FakeSampler(sample), None, FakePoller(jarvis), ctl)
                init = api.init(section)
                snap = json.loads(json.dumps(api.snapshot(), default=str))
                layout_info = ctl.layout.info()
                i18n.load(other)
                other_i18n = api.i18n()
                other_i18n["lang"] = other
                i18n.load(lang)
                cases.append({"name": f"{lang}/{layout}/{section or 'panel'}/{name}", "section": section, "init": init,
                              "snapshot": snap, "counter": ctl.counter_payload(), "counter2": ctl.counter_payload(0), "other_i18n": other_i18n, "fallback": api.i18n_fallback(),
                              "layout_info": layout_info})
    i18n.load("en")
    return cases


def test_api_init_carries_strings_for_the_page() -> None:
    cases = build_cases()
    assert cases and all(c["init"].get("strings") for c in cases)


def test_js_error_is_logged(caplog) -> None:
    api = Api(Config(), None, None, None, None)
    with caplog.at_level("WARNING"):
        assert api.js_error("boom\nline (line 3)") is True
    assert "boom" in caplog.text


@pytest.mark.skipif(find_node() is None, reason="node is not available (set NODE)")
def test_page_renders_without_exceptions(tmp_path: Path) -> None:
    fixture = tmp_path / "cases.json"
    fixture.write_text(json.dumps(build_cases()), encoding="utf-8")
    html = ROOT.parent / "ultimate_overlay" / "ui" / "index.html"
    res = subprocess.run([find_node(), str(ROOT / "ui_render_check.js"), str(html), str(fixture)],
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    print(res.stdout)
    assert res.returncode == 0, res.stdout + res.stderr
