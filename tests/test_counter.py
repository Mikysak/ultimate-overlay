"""The in-game mini counter: settings validation, item texts (both languages), geometry, persistence, the PresentMon
download script and the locale keys the counter uses."""
from __future__ import annotations

import hashlib
import io
import json
from types import SimpleNamespace

import pytest

from ultimate_overlay import config, counter, i18n
from ultimate_overlay.config import Config
from ultimate_overlay.fps import FpsMonitor, FpsReading, FpsState
from ultimate_overlay.layout import Layout, valid_page, valid_section

SAMPLE = {"cpu": {"temp_c": 71.4}, "gpus": [{"name": "iGPU", "percent": 3, "temp_c": 40},
                                             {"name": "RTX", "mem_total_mb": 12227, "percent": 52.4, "temp_c": 64.2}]}


def texts(items, fps, sample=SAMPLE, clock="14:32"):
    return {r["id"]: (r["label"], r["value"]) for r in counter.build_items(items, fps, sample, clock)}


# --- validation
def test_items_and_corner_validation():
    assert counter.valid_items(["clock", "fps", "fps"]) == ["fps", "clock"]  # strip order, no duplicates
    assert counter.valid_items([]) == []
    assert counter.valid_items(["fps", "nope"]) is None and counter.valid_items("fps") is None
    assert counter.valid_items([1]) is None
    assert counter.valid_corner("bottom-right") == "bottom-right" and counter.valid_corner("middle") is None
    assert counter.valid_corner(None) is None


def write(tmp_path, body: str):
    p = tmp_path / "c.toml"
    p.write_text(body, encoding="utf-8")
    return config.load(p, tmp_path / "none.toml")


def test_config_defaults_and_validation(tmp_path):
    c = write(tmp_path, "").counter
    assert (c.enabled, c.hotkey, c.corner, c.opacity) == (False, "ctrl+shift+f", "top-left", 0.85)
    assert c.items == ["fps", "cpu_temp", "gpu_temp", "gpu_load"] and c.presentmon_path.endswith("PresentMon-2.6.1-x64.exe")
    ok = write(tmp_path, '[counter]\nenabled = true\ncorner = "bottom-right"\nitems = ["clock", "fps"]\nopacity = 1\nhotkey = ""\n')
    assert ok.counter.items == ["fps", "clock"] and ok.counter.hotkey == ""
    for bad in ('corner = "centre"', 'items = ["fps", "temperature"]', 'items = "fps"', "opacity = 0.05", "opacity = 2",
                'opacity = "x"', 'hotkey = "f"', 'hotkey = "ctrl+shift+zz"', 'hotkey = "ctrl+shift+o"', "enabled = 1",
                'presentmon_path = ""', "unknown_key = 1"):
        with pytest.raises(ValueError):
            write(tmp_path, "[counter]\n" + bad + "\n")


def test_effective_settings_prefer_the_saved_choice():
    cfg = Config().counter
    assert counter.effective(cfg, {}) == {"enabled": False, "corner": "top-left", "items": cfg.items, "opacity": 0.85,
                                          "show_tech": True}
    got = counter.effective(cfg, {"enabled": True, "corner": "top-right", "items": ["clock"]})
    assert got["enabled"] is True and got["corner"] == "top-right" and got["items"] == ["clock"]


# --- layout persistence and page ids
def test_layout_persists_counter_choices(tmp_path):
    lay = Layout(tmp_path / "l.json")
    assert lay.counter == {}
    assert lay.set_counter(enabled=True, corner="top-right", items=["clock", "fps"]) and lay.save()
    again = Layout(tmp_path / "l.json").load()
    assert again.counter == {"enabled": True, "corner": "top-right", "items": ["fps", "clock"]}
    assert not lay.set_counter(enabled="yes") and not lay.set_counter(corner="x") and not lay.set_counter(items=["x"])
    assert lay.counter["corner"] == "top-right"  # a refused change leaves everything as it was
    (tmp_path / "bad.json").write_text(json.dumps({"counter": {"enabled": 1, "corner": "x", "items": ["zz"]}}))
    assert Layout(tmp_path / "bad.json").load().counter == {}


def test_counter_is_a_page_but_not_a_layout_section():
    assert valid_page("counter") == "counter" and valid_page("media") == "media" and valid_page("x") is None
    assert valid_section("counter") is None  # no lock / enable / layout slot for it
    assert "counter" not in Layout().enabled_ids()


# --- texts
def test_fps_item_variants():
    plain = FpsState("ok", FpsReading(142.4, None, 100.0, False))
    assert texts(["fps"], plain)["fps"] == ("FPS", "142")
    fg = FpsState("ok", FpsReading(142.4, 71.2, 58.0, True))
    assert texts(["fps"], fg)["fps"] == ("FPS · FG", "142 · real 71")  # generation seen, technology unknown
    assert texts(["fps"], FpsState("off"))["fps"] == ("FPS", "–")
    assert texts(["fps"], FpsState("ok"))["fps"] == ("FPS", "–")  # running, nothing presented yet
    assert texts(["fps_low"], fg)["fps_low"] == ("1% low", "58")
    assert texts(["fps_low"], FpsState("off"))["fps_low"][1] == "–"


def test_permission_and_missing_states_are_localized():
    i18n.load("en")
    assert texts(["fps"], FpsState("permission"))["fps"] == ("", "FPS: needs permission")
    assert texts(["fps"], FpsState("missing"))["fps"][1] == "FPS: PresentMon missing"
    i18n.load("cs")
    assert texts(["fps"], FpsState("permission"))["fps"][1] == "FPS: chybí oprávnění"
    row = counter.build_items(["fps"], FpsState("permission"), None, "")[0]
    assert row["warn"] is True


def test_sensor_items_use_the_main_gpu_and_survive_missing_data():
    got = texts(["cpu_temp", "gpu_temp", "gpu_load", "clock"], FpsState("off"))
    assert got["cpu_temp"][1] == "71°C" and got["gpu_temp"][1] == "64°C" and got["gpu_load"][1] == "52%"
    assert got["clock"] == ("", "14:32")
    empty = texts(["cpu_temp", "gpu_temp", "gpu_load"], FpsState("off"), sample=None)
    assert all(v[1] == "–" for v in empty.values())
    assert counter.main_gpu({"gpus": [{"name": "a"}]})["name"] == "a" and counter.main_gpu({}) is None


def test_czech_labels():
    i18n.load("cs")
    assert texts(["gpu_load"], FpsState("off"))["gpu_load"][0] == "Zátěž GPU"
    fg = FpsState("ok", FpsReading(142.0, 71.0, None, True))
    assert texts(["fps"], fg)["fps"][1] == "142 · reálné 71"


# --- geometry
def test_position_in_every_corner():
    area = (0, 0, 1920, 1080)
    assert counter.counter_position("top-left", area, 300, 30, 12) == (12, 12)
    assert counter.counter_position("top-right", area, 300, 30, 12) == (1608, 12)
    assert counter.counter_position("bottom-left", area, 300, 30, 12) == (12, 1038)
    assert counter.counter_position("bottom-right", area, 300, 30, 12) == (1608, 1038)
    assert counter.counter_position("top-left", (1920, 0, 3840, 1080), 300, 30, 12) == (1932, 12)  # a second monitor


def test_strip_width_grows_with_the_content():
    short = counter.strip_size(counter.build_items(["fps"], FpsState("off"), None, ""))
    long = counter.strip_size(counter.build_items(["fps", "cpu_temp", "gpu_temp", "gpu_load", "clock"],
                                                  FpsState("ok", FpsReading(142, 71, None, True)), SAMPLE, "14:32"))
    assert long[0] > short[0] > 60 and long[1] == counter.HEIGHT


# --- manager (no window)
class Sampler:
    def __init__(self, watch: float) -> None:
        self.watch_interval = watch

    def set_watch_interval(self, s: float) -> None:
        self.watch_interval = s


def manager(tmp_path, watch=5.0):
    cfg = Config()
    lay = Layout(tmp_path / "l.json")
    sampler = Sampler(watch)
    mgr = counter.CounterManager(cfg, lay, lambda: SAMPLE, sampler, monitor=FpsMonitor("x.exe", runner=lambda a: None))
    return mgr, lay, sampler


def test_manager_toggle_saves_and_speeds_up_the_light_sampling(tmp_path):
    mgr, lay, sampler = manager(tmp_path, watch=5.0)
    mgr.set_enabled(True)
    assert mgr.is_on() and sampler.watch_interval == counter.SENSOR_PERIOD_S
    assert Layout(tmp_path / "l.json").load().counter["enabled"] is True
    mgr.toggle()
    assert not mgr.is_on() and sampler.watch_interval == 5.0
    assert mgr.fps.target() is None
    off, _, s2 = manager(tmp_path, watch=0.0)  # alerts off: no light sampling by default
    off.set_enabled(True, save=False)
    assert s2.watch_interval == counter.SENSOR_PERIOD_S
    off.set_enabled(False, save=False)
    assert s2.watch_interval == 0.0


def test_manager_applies_valid_settings_only(tmp_path):
    mgr, lay, _ = manager(tmp_path)
    assert mgr.apply_settings(corner="bottom-left", items=["clock"])
    assert mgr.info()["corner"] == "bottom-left" and mgr.info()["items"] == ["clock"]
    assert not mgr.apply_settings(corner="nowhere") and mgr.info()["corner"] == "bottom-left"
    assert mgr.info()["items_all"] == list(counter.ITEMS) and len(mgr.info()["corners"]) == 4


def test_payload_shape():
    p = counter.payload(counter.effective(Config().counter, {}), FpsState("ok", FpsReading(60, None, None, False)),
                        SAMPLE, "10:00")
    assert [i["id"] for i in p["items"]] == ["fps", "cpu_temp", "gpu_temp", "gpu_load"] and p["opacity"] == 0.85


# --- locale keys of the counter exist in every language
def test_counter_locale_keys_in_every_language():
    base = {k for k in json.loads((i18n.LOCALES_DIR / "en.json").read_text(encoding="utf-8")) if "counter" in k}
    assert {"counter.fps.permission", "counter.real", "ui.counter.show"} <= base
    for lang in i18n.available():
        got = {k for k in json.loads((i18n.LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8")) if "counter" in k}
        assert got == base, lang


# --- the PresentMon download script
def load_script():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("get_presentmon", Path(__file__).resolve().parent.parent / "scripts" / "get_presentmon.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_download_script_pins_the_release():
    mod = load_script()
    assert mod.URL == "https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe"
    assert mod.SIZE == 980320 and mod.SHA256 == "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"


def test_download_refuses_a_wrong_file_and_accepts_the_right_one(tmp_path, monkeypatch):
    mod = load_script()
    target = tmp_path / "t" / "pm.exe"

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with pytest.raises(RuntimeError, match="size"):
        mod.download(target, opener=lambda url, timeout: Resp(b"MZ" * 10))
    assert not target.exists()
    good = b"x" * mod.SIZE
    with pytest.raises(RuntimeError, match="SHA-256"):  # right size, wrong content
        mod.download(target, opener=lambda url, timeout: Resp(good))
    assert not target.exists() and not list(target.parent.glob("*")) if target.parent.exists() else True
    monkeypatch.setattr(mod, "SHA256", hashlib.sha256(good).hexdigest())
    assert mod.download(target, opener=lambda url, timeout: Resp(good)) == target and target.read_bytes() == good
    assert mod.download(target, opener=lambda *a, **k: pytest.fail("already there")) == target  # no second download


# --- technology tag, stacking, the setting
def test_tech_tag_text_and_the_setting_to_hide_it():
    stacked = FpsState("ok", FpsReading(240.0, 60.0, None, True, ("dlss", "lsfg")))
    assert texts(["fps"], stacked)["fps"] == ("FPS · DLSS FG + LSFG", "240 · real 60")
    for techs, tag in ((("fsr",), "FSR FG"), (("xess",), "XeSS FG"), (("afmf",), "AFMF"), (("smooth",), "Smooth Motion"),
                       (("fsr", "afmf"), "FSR FG + AFMF"), ((), "FG")):
        got = counter.fps_item(FpsState("ok", FpsReading(120, 60, None, True, techs)))
        assert got["label"] == "FPS · " + tag
    hidden = counter.fps_item(FpsState("ok", FpsReading(240, 60, None, True, ("dlss", "lsfg"))), show_tech=False)
    assert hidden == {"id": "fps", "label": "FPS", "value": "240 · real 60"}
    plain = counter.fps_item(FpsState("ok", FpsReading(142, None, None, False)))
    assert plain["label"] == "FPS" and plain["value"] == "142"  # no generation: no tag
    i18n.load("cs")
    assert counter.fps_item(FpsState("ok", FpsReading(240, 60, None, True, ("afmf",))))["value"] == "240 · reálné 60"
    i18n.load("en")


def test_tag_widens_the_strip_and_payload_honours_the_setting():
    s = counter.effective(Config().counter, {})
    fg = FpsState("ok", FpsReading(240.0, 60.0, None, True, ("dlss", "lsfg")))
    on = counter.payload(s, fg, SAMPLE, "10:00")
    off = counter.payload({**s, "show_tech": False}, fg, SAMPLE, "10:00")
    assert on["items"][0]["label"] == "FPS · DLSS FG + LSFG" and off["items"][0]["label"] == "FPS"
    assert counter.strip_size(on["items"])[0] > counter.strip_size(off["items"])[0]


def test_show_tech_setting_validated_persisted_and_configured(tmp_path):
    lay = Layout(tmp_path / "l.json")
    assert lay.set_counter(show_tech=False) and lay.save()
    assert Layout(tmp_path / "l.json").load().counter == {"show_tech": False}
    assert not lay.set_counter(show_tech="no") and lay.counter["show_tech"] is False
    assert counter.effective(Config().counter, lay.counter)["show_tech"] is False
    assert write(tmp_path, "").counter.show_tech is True
    assert write(tmp_path, "[counter]\nshow_tech = false\n").counter.show_tech is False
    with pytest.raises(ValueError):
        write(tmp_path, "[counter]\nshow_tech = 1\n")
    mgr, _, _ = manager(tmp_path)
    assert mgr.apply_settings(show_tech=False) and mgr.info()["show_tech"] is False


def test_lossless_probe_needs_a_covering_window_of_the_right_process():
    clock = [0.0]
    names = {10: "game.exe", 20: "LosslessScaling.exe", 30: "chrome.exe"}
    seen = []

    def windows(mon):
        seen.append(mon)
        return {10, 30} if mon == "m1" else {10, 20}

    probe = counter.LosslessProbe(3.0, lambda: clock[0], windows, lambda pid: names.get(pid, ""))
    assert probe.active("m1") is False and probe.active("m2") is True  # another monitor: asked again
    assert probe.active("m2") is True and len(seen) == 2  # cached for `period`
    clock[0] = 3.5
    assert probe.active("m2") is True and len(seen) == 3
    assert probe.is_lossless(20) and not probe.is_lossless(10)

    def boom(_mon):
        raise OSError("x")

    assert counter.LosslessProbe(3.0, lambda: 0.0, boom, lambda p: "").active("m") is False


def test_covers_geometry():
    from ultimate_overlay.screen import covers

    mon = (0, 0, 2560, 1440)
    assert covers((0, 0, 2560, 1440), mon) and covers((-8, -8, 2568, 1448), mon) and covers((1, 1, 2559, 1439), mon)
    assert not covers((100, 100, 2000, 1000), mon) and not covers(None, mon) and not covers(mon, None)
