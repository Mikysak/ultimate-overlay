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
    assert c.items == ["fps", "rfps", "fps_low"] and c.presentmon_path.endswith("PresentMon-2.6.1-x64.exe")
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
    assert again.counter == {"enabled": True, "corner": "top-right", "items": ["fps", "clock"], "items_v": counter.ITEMS_VERSION}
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
    assert texts(["fps"], fg)["fps"] == ("FPS · FG", "142")  # generation seen, technology unknown
    assert "sub" not in counter.fps_item(fg)  # no "real N" sub-slot any more: RFPS is its own cell
    assert texts(["rfps"], fg)["rfps"] == ("RFPS", "71")
    assert texts(["rfps"], plain)["rfps"] == ("RFPS", "142")  # without frame generation RFPS = FPS: the cell never goes away
    assert texts(["rfps"], FpsState("off"))["rfps"] == ("RFPS", "–")
    big = counter.fps_item(FpsState("ok", FpsReading(123456.0, 5000.0, 99999.0, True)))
    assert big["value"] == "9999"  # never wider than the reserved digits
    est = FpsState("ok", FpsReading(165.0, 102.0, None, True, ("lsfg",), True))
    assert texts(["fps", "rfps"], est) == {"fps": ("FPS · LSFG", "~165"), "rfps": ("RFPS", "102")}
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
    assert texts(["rfps"], fg)["rfps"] == ("RFPS", "71")  # an acronym: the same label in every language


# --- geometry
def test_position_in_every_corner():
    area = (0, 0, 1920, 1080)
    assert counter.counter_position("top-left", area, 300, 30, 12) == (12, 12)
    assert counter.counter_position("top-right", area, 300, 30, 12) == (1608, 12)
    assert counter.counter_position("bottom-left", area, 300, 30, 12) == (12, 1038)
    assert counter.counter_position("bottom-right", area, 300, 30, 12) == (1608, 1038)
    assert counter.counter_position("top-left", (1920, 0, 3840, 1080), 300, 30, 12) == (1932, 12)  # a second monitor


def test_strip_size_depends_on_the_items_only_never_on_the_readings():
    i18n.load("en")
    all_items = list(counter.ITEMS)
    one, many = counter.strip_size(["fps"]), counter.strip_size(all_items)
    assert many[0] > one[0] > 60 and many[1] == counter.HEIGHT == one[1]
    assert counter.strip_size(["clock", "fps"]) == counter.strip_size(["fps", "clock"])  # order does not matter
    # a long sequence of changing readings (FG on / off, 1 -> 4 digits, missing sensors, warnings): the size never moves
    sizes, widths = set(), set()
    readings = [FpsState("off"), FpsState("permission"), FpsState("missing"), FpsState("ok"),
                FpsState("ok", FpsReading(7.0, None, 3.0, False)), FpsState("ok", FpsReading(142.0, 71.0, 58.0, True)),
                FpsState("ok", FpsReading(1000.0, 999.0, 888.0, True, ("dlss", "lsfg"))),
                FpsState("ok", FpsReading(99999.0, 99999.0, None, True, ("fsr", "afmf"))), FpsState("ok", FpsReading(0.0, 0.0, 0.0, True))]
    samples = [None, {}, SAMPLE, {"cpu": {"temp_c": 100.4}, "gpus": [{"percent": 100, "temp_c": 100, "mem_total_mb": 1}]},
               {"cpu": {"temp_c": 5}, "gpus": [{"percent": 0, "temp_c": 9, "mem_total_mb": 1}]}]
    for tech in (True, False):
        for fps in readings:
            for smp in samples:
                for clock in ("00:00", "23:59", "9:05"):
                    rowset = counter.build_items(all_items, fps, smp, clock, tech)
                    sizes.add((tech, counter.strip_size([r["id"] for r in rowset], tech)))
                    widths.add((tech, tuple(r["w"] for r in rowset)))
                    assert all(len(r["value"]) <= 5 or r.get("wrap") for r in rowset)
    assert len(sizes) == 2 and len(widths) == 2  # one size / one set of cell widths per show_tech value, whatever the readings
    assert counter.strip_size(all_items, True)[0] > counter.strip_size(all_items, False)[0]  # the tag slot is reserved only when shown
    assert sum(r["w"] for r in counter.build_items(all_items, FpsState("off"), None, "", True)) + 20 == many[0]


def test_cell_widths_follow_the_language_not_the_values():
    i18n.load("en")
    en = counter.strip_size(["fps", "gpu_load"], False)
    i18n.load("cs")
    cs = counter.strip_size(["fps", "gpu_load"], False)
    i18n.load("en")
    assert cs[0] != en[0]  # "reálné" / "Zátěž GPU" need more room than "real" / "GPU load"
    assert counter.item_width("clock") == counter.item_width("clock") and counter.item_width("cpu_temp") >= 5 * counter.CHAR_PX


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
    assert [i["id"] for i in p["items"]] == ["fps", "rfps", "fps_low"] and p["opacity"] == 0.85


# --- locale keys of the counter exist in every language
def test_counter_locale_keys_in_every_language():
    base = {k for k in json.loads((i18n.LOCALES_DIR / "en.json").read_text(encoding="utf-8")) if "counter" in k}
    assert {"counter.fps.permission", "counter.rfps", "ui.counter.show"} <= base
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
    assert texts(["fps"], stacked)["fps"] == ("FPS · DLSS FG + LSFG", "240")
    for techs, tag in ((("fsr",), "FSR FG"), (("xess",), "XeSS FG"), (("afmf",), "AFMF"), (("smooth",), "Smooth Motion"),
                       (("fsr", "afmf"), "FSR FG + AFMF"), ((), "FG")):
        got = counter.fps_item(FpsState("ok", FpsReading(120, 60, None, True, techs)))
        assert got["label"] == "FPS · " + tag
    hidden = counter.fps_item(FpsState("ok", FpsReading(240, 60, None, True, ("dlss", "lsfg"))), show_tech=False)
    assert hidden == {"id": "fps", "label": "FPS", "value": "240"}
    plain = counter.fps_item(FpsState("ok", FpsReading(142, None, None, False)))
    assert plain["label"] == "FPS" and plain["value"] == "142"  # no generation: no tag
    i18n.load("cs")
    assert counter.rfps_item(FpsState("ok", FpsReading(240, 60, None, True, ("afmf",))))["label"] == "RFPS"
    i18n.load("en")


def test_tag_widens_the_strip_and_payload_honours_the_setting():
    s = counter.effective(Config().counter, {})
    fg = FpsState("ok", FpsReading(240.0, 60.0, None, True, ("dlss", "lsfg")))
    on = counter.payload(s, fg, SAMPLE, "10:00")
    off = counter.payload({**s, "show_tech": False}, fg, SAMPLE, "10:00")
    assert on["items"][0]["label"] == "FPS · DLSS FG + LSFG" and off["items"][0]["label"] == "FPS"
    assert counter.strip_size(s["items"], True)[0] > counter.strip_size(s["items"], False)[0]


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


# --- drag / lock / hotkeys (the counter behaves like a section widget)
def test_layout_persists_counter_position_and_lock(tmp_path):
    lay = Layout(tmp_path / "l.json")
    assert lay.set_counter_position(300, -40) and lay.set_counter(locked=True) and lay.save()
    again = Layout(tmp_path / "l.json").load()
    assert again.counter == {"locked": True, "x": 300, "y": -40}
    assert counter.saved_position(again.counter) == (300, -40)
    assert not lay.set_counter_position("1", 2) and not lay.set_counter_position(True, 2) and not lay.set_counter_position(2 ** 40, 0)
    assert not lay.set_counter(locked="yes") and lay.counter["x"] == 300
    assert lay.clear_counter_position() and not lay.clear_counter_position()
    assert counter.saved_position(lay.counter) is None and lay.counter["locked"] is True  # the lock outlives a reset
    (tmp_path / "bad.json").write_text(json.dumps({"counter": {"x": 5, "locked": "x"}}))
    assert Layout(tmp_path / "bad.json").load().counter == {}  # half a position / a non-bool lock are dropped


def test_placement_uses_the_saved_position_snapped_to_a_monitor():
    area, mons = (0, 0, 1920, 1080), [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]
    assert counter.counter_rect(None, "top-right", area, 300, 48, 12, mons) == (1608, 12)  # no drag: the corner
    assert counter.counter_rect((500, 400), "top-right", area, 300, 48, 12, mons) == (500, 400)  # dragged: kept as is
    assert counter.counter_rect((2500, 400), "top-left", area, 300, 48, 12, mons) == (2500, 400)  # on the second monitor
    assert counter.counter_rect((3800, 400), "top-left", area, 300, 48, 12, mons) == (3540, 400)  # pulled onto the monitor
    assert counter.counter_rect((6000, 9000), "top-left", area, 300, 48, 12, [(0, 0, 1920, 1080)]) == (1620, 1032)  # monitor unplugged
    assert counter.counter_rect((50, 50), "top-left", area, 300, 48, 12, []) == (50, 50)


def test_a_drag_is_noticed_saved_and_ignored_when_locked(tmp_path):
    mgr, lay, _ = manager(tmp_path)
    assert not mgr.note_rect((10, 10, 100, 48))  # never placed: nothing to compare with
    mgr._placed = (12, 12, 240, 48)
    assert not mgr.note_rect((12, 12, 260, 48)) and lay.counter == {}  # a size change is ours, not a drag
    assert mgr.note_rect((400, 300, 240, 48))
    assert lay.counter == {"x": 400, "y": 300} and mgr._placed[:2] == (400, 300)
    assert Layout(tmp_path / "l.json").load().counter["x"] == 400  # saved to disk
    assert not mgr.note_rect((400, 300, 240, 48))  # the same place again: not a new drag
    assert mgr.set_locked(True) and lay.counter["locked"] is True and mgr.info()["locked"] is True
    assert not mgr.note_rect((900, 900, 240, 48)) and lay.counter["x"] == 400  # locked: put back, not saved
    assert mgr.set_locked(False) and mgr.info()["locked"] is False and not mgr.set_locked("yes")
    assert counter.moved_by_user((1, 2, 3, 4), (1, 2, 9, 9)) is False and counter.moved_by_user(None, (1, 2, 3, 4)) is False


def test_reset_position_and_a_new_corner_forget_the_dragged_place(tmp_path):
    mgr, lay, _ = manager(tmp_path)
    lay.set_counter_position(700, 500)
    assert mgr.info()["moved"] is True
    assert mgr.reset_position() and mgr.info()["moved"] is False and mgr._placed is None
    assert Layout(tmp_path / "l.json").load().counter == {}
    lay.set_counter_position(700, 500)
    assert mgr.apply_settings(items=["clock"]) and mgr.info()["moved"] is True  # unrelated change: stays
    assert mgr.apply_settings(corner=Config().counter.corner) and mgr.info()["moved"] is True  # same corner: stays
    assert mgr.apply_settings(corner="bottom-right") and mgr.info()["moved"] is False  # chosen anew: corner wins


def test_main_hotkey_shows_and_hides_the_counter_with_the_overlay(tmp_path):
    mgr, lay, sampler = manager(tmp_path, watch=5.0)
    mgr.set_overlay_visible(False)  # the overlay starts hidden
    mgr.set_enabled(True, save=False, reveal=False)  # enabled in Settings, waits for the first showing
    assert mgr.is_on() and not mgr.visible() and sampler.watch_interval == 5.0
    mgr.set_overlay_visible(True)  # main hotkey: show
    assert mgr.visible() and sampler.watch_interval == counter.SENSOR_PERIOD_S
    mgr.set_overlay_visible(False)  # main hotkey: hide hides everything, the setting stays
    assert mgr.is_on() and not mgr.visible() and sampler.watch_interval == 5.0 and mgr.fps.target() is None
    mgr.set_overlay_visible(True)
    assert mgr.visible()
    off, _, _ = manager(tmp_path)  # not enabled: the overlay's showing never brings it up
    off.set_overlay_visible(False)
    off.set_overlay_visible(True)
    assert not off.is_on() and not off.visible()


def test_counter_hotkey_flips_the_setting_and_does_not_fight_the_main_hotkey(tmp_path):
    mgr, lay, _ = manager(tmp_path)
    mgr.set_overlay_visible(False)
    mgr.toggle()  # Ctrl+Shift+F over a hidden overlay: on and shown right away, saved
    assert mgr.is_on() and mgr.visible() and Layout(tmp_path / "l.json").load().counter["enabled"] is True
    mgr.set_overlay_visible(True)  # main hotkey shows the overlay: the counter stays
    assert mgr.visible()
    mgr.set_overlay_visible(False)  # main hotkey hides the overlay and the counter
    assert mgr.is_on() and not mgr.visible()
    mgr.toggle()  # enabled but hidden with the overlay: the counter hotkey reveals it, it does not switch it off
    assert mgr.is_on() and mgr.visible()
    mgr.toggle()  # shown: now it switches off (saved)
    assert not mgr.is_on() and not mgr.visible() and Layout(tmp_path / "l.json").load().counter["enabled"] is False
    mgr.set_overlay_visible(True)  # a disabled counter does not come back with the overlay
    assert not mgr.visible()
    mgr.toggle()
    assert mgr.visible()


def test_counter_window_style_is_never_activated_and_click_through_only_in_a_game():
    from ultimate_overlay import screen

    for ex in (0, screen.WS_EX_LAYERED, screen.WS_EX_APPWINDOW):
        in_game, _ = screen.counter_style(ex, True)
        desk, was = screen.counter_style(ex, False)
        for style in (in_game, desk):
            assert style & screen.WS_EX_NOACTIVATE and style & screen.WS_EX_LAYERED and style & screen.WS_EX_TOOLWINDOW
            assert not style & screen.WS_EX_APPWINDOW
        assert in_game & screen.WS_EX_TRANSPARENT and not desk & screen.WS_EX_TRANSPARENT
        assert was == bool(ex & screen.WS_EX_LAYERED)
    again, _ = screen.counter_style(screen.counter_style(0, True)[0], False)  # leaving the game: clickable again
    assert not again & screen.WS_EX_TRANSPARENT


def test_api_lock_and_reset_reach_the_manager(tmp_path):
    from ultimate_overlay.app import Api

    mgr, lay, _ = manager(tmp_path)
    ctl = SimpleNamespace(counter=mgr, counter_info=mgr.info)
    api = Api(Config(), None, None, None, ctl)
    assert api.counter_lock(True) == {"ok": True, "locked": True} and lay.counter["locked"] is True
    assert api.counter_lock("x") == {"ok": False, "locked": None}
    lay.set_counter_position(5, 6)
    got = api.counter_reset()
    assert got["ok"] and got["counter"]["moved"] is False
    assert api.counter_info()["locked"] is True


def test_counter_hotkey_label_text_mentions_the_main_hotkey_in_both_languages():
    for lang in ("en", "cs"):
        i18n.load(lang)
        assert "{hotkey}" in i18n.t("ui.counter.hotkey") and i18n.t("ui.counter.reset") != "ui.counter.reset"
    i18n.load("en")


# --- the counter does not follow the momentary foreground window between monitors
MAIN, SIDE = (0, 0, 1920, 1080), (1920, 0, 3840, 1080)


def test_game_on_a_secondary_monitor_keeps_the_counter_there_when_the_focus_moves():
    mons = [MAIN, SIDE]
    area, remembered = counter.pick_area(SIDE, None, mons, MAIN)  # full-screen game on the second monitor
    assert area == SIDE and remembered == SIDE
    pos = counter.counter_rect(None, "top-left", area, 300, 48, 12, mons)
    for _ in range(3):  # the user clicks on the main monitor / the desktop: no game in front any more
        area2, remembered = counter.pick_area(None, remembered, mons, MAIN)
        assert area2 == SIDE and counter.counter_rect(None, "top-left", area2, 300, 48, 12, mons) == pos == (1932, 12)
    assert counter.pick_area(MAIN, remembered, mons, MAIN) == (MAIN, MAIN)  # only a game on another monitor moves it
    assert counter.pick_area(None, None, mons, MAIN) == (MAIN, None)  # no game ever seen: the main work area


def test_a_forgotten_monitor_falls_back_and_the_saved_position_ignores_the_foreground():
    area, remembered = counter.pick_area(None, SIDE, [MAIN], MAIN)  # the second monitor was unplugged
    assert area == MAIN and remembered is None
    mons = [MAIN, SIDE]
    # a dragged position is honoured whatever monitor the game / the focus is on ...
    assert counter.counter_rect((2400, 300), "top-left", MAIN, 300, 48, 12, mons) == (2400, 300)
    assert counter.counter_rect((2400, 300), "top-left", SIDE, 300, 48, 12, mons) == (2400, 300)
    # ... and is snapped onto a connected monitor only when its own monitor is gone
    assert counter.counter_rect((2400, 300), "top-left", MAIN, 300, 48, 12, [MAIN]) == (1620, 300)


# --- defaults, migration, no blinking
def test_default_items_are_what_other_widgets_do_not_show():
    assert counter.DEFAULT_ITEMS == ("fps", "rfps", "fps_low") and Config().counter.items == list(counter.DEFAULT_ITEMS)
    assert {"cpu_temp", "gpu_temp", "gpu_load", "clock"} <= set(counter.ITEMS)  # still available in Settings


def test_old_default_item_list_is_migrated_once(tmp_path):
    f = tmp_path / "l.json"
    f.write_text(json.dumps({"counter": {"items": ["fps", "cpu_temp", "gpu_temp", "gpu_load"]}}))
    assert Layout(f).load().counter["items"] == ["fps", "rfps", "fps_low"]
    f.write_text(json.dumps({"counter": {"items": ["fps", "gpu_temp"]}}))  # customised: untouched
    assert Layout(f).load().counter["items"] == ["fps", "gpu_temp"]
    lay = Layout(f).load()  # the user picks the old set again later: already migrated once, so it stays
    assert lay.set_counter(items=["fps", "cpu_temp", "gpu_temp", "gpu_load"]) and lay.save()
    assert Layout(f).load().counter["items"] == ["fps", "cpu_temp", "gpu_temp", "gpu_load"]


def test_rfps_cell_has_a_fixed_width_in_both_languages():
    for lang in ("en", "cs"):
        i18n.load(lang)
        assert counter.item_width("rfps") >= counter.FPS_DIGITS * counter.CHAR_PX + counter.PAD_PX
    i18n.load("en")
    assert counter.strip_size(["fps", "rfps"]) == counter.strip_size(["rfps", "fps"])


def test_fps_hold_keeps_the_last_value_through_gaps():
    hold = counter.FpsHold(3.0)
    good = FpsState("ok", FpsReading(100.0, None, 60.0, False))
    gaps = [FpsState("ok"), FpsState("starting"), FpsState("error")]
    shown = [hold.update(good, 0.0)]
    for i, state in enumerate(gaps * 2):  # occasional missing readings, never two different outputs in a row
        shown.append(hold.update(state, 0.4 * (i + 1)))
    assert all(x.reading.displayed == 100.0 for x in shown)
    fresh = FpsState("ok", FpsReading(90.0, None, None, False))
    assert hold.update(fresh, 2.9).reading.displayed == 90.0
    assert hold.update(FpsState("ok"), 5.0).reading.displayed == 90.0  # within the grace period
    assert hold.update(FpsState("ok"), 6.0).reading.displayed is None  # after it: the dash
    assert hold.update(FpsState("permission"), 6.1).status == "permission"  # a real problem shows at once
    hold.update(fresh, 7.0)
    assert hold.update(FpsState("off"), 7.1).status == "off" and hold.update(FpsState("ok"), 7.2).reading.displayed is None


def _tracker(alive: dict):
    calls = []

    def visible(pid, mon, cover):
        calls.append(pid)
        return alive.get(pid, False)

    return counter.GameTracker(visible), calls


def test_game_kept_when_focus_moves_to_another_monitor_or_ls_covers_it():
    tr, _ = _tracker({10: True})
    mon = (-2560, 0, 0, 1440)
    assert tr.update((10, mon, True)) == (10, mon)
    for _ in range(5):  # focus on the other monitor / an LS window in front: no foreground game, game window still visible
        assert tr.update(None) == (10, mon)


def test_game_dropped_when_minimised_or_gone_and_switched_for_another_game():
    alive = {10: True, 11: True}
    tr, _ = _tracker(alive)
    tr.switch_after = 0.0  # the switch delay has its own test
    mon = (-2560, 0, 0, 1440)
    tr.update((10, mon, True))
    assert tr.update((11, (0, 0, 2560, 1440), True)) == (11, (0, 0, 2560, 1440))  # another game in front
    alive[11] = False  # minimised / exited
    assert tr.update(None) is None
    assert tr.update(None) is None


def test_visibility_probe_error_keeps_the_game():
    def boom(*_a):
        raise OSError("x")

    tr = counter.GameTracker(boom)
    tr.update((10, "m", True))
    assert tr.update(None) == (10, "m")


def test_ls_debounce_does_not_flap_and_does_not_restart_presentmon():
    from ultimate_overlay.fps import FpsMonitor
    from tests.test_fps import Runner, Clock

    clock = [0.0]
    deb = counter.LsDebounce(6.0, lambda: clock[0])
    assert deb.value(10, True) is True  # first answer taken
    clock[0] = 1.0
    assert deb.value(10, False) is True  # a one-off miss
    clock[0] = 2.0
    assert deb.value(10, True) is True
    clock[0] = 3.0
    assert deb.value(10, False) is True
    clock[0] = 8.0
    assert deb.value(10, False) is True  # candidate since 3.0: 5 s, not yet
    clock[0] = 10.0
    assert deb.value(10, False) is False  # 7 s: flips
    # stable input: PresentMon is started exactly once
    runner = Runner()
    mon = FpsMonitor("pm.exe", runner=runner, clock=Clock())
    for _ in range(10):
        mon.set_target(10, "g.exe", ("LosslessScaling.exe",))
    assert len(runner.calls) == 1
    mon.stop()


def test_pick_mostly_covers():
    from ultimate_overlay.screen import mostly_covers

    mon = (-2560, 0, 0, 1440)
    assert mostly_covers((-2560, 0, 0, 1440), mon) and mostly_covers((-2560, 0, 0, 1400), mon)
    assert not mostly_covers((100, 100, 900, 700), mon) and not mostly_covers(None, mon)


def test_tracker_ignores_a_fullscreen_window_flashing_up_briefly():
    from ultimate_overlay.counter import GameTracker
    now = [0.0]
    tr = GameTracker(lambda pid, mon, cover: True, clock=lambda: now[0], switch_after=3.0)
    assert tr.update((100, "m1", True)) == (100, "m1")
    now[0] = 1.0
    assert tr.update((200, "m1", True)) == (100, "m1")  # a snipping overlay / short fullscreen: game kept
    now[0] = 2.0
    assert tr.update(None) == (100, "m1")
    now[0] = 3.0
    assert tr.update((200, "m1", True)) == (100, "m1")  # seen again, the 3 s start now
    now[0] = 6.5
    assert tr.update((200, "m1", True)) == (200, "m1")  # stayed in front: switched


def test_snipping_overlay_is_not_a_game():
    from ultimate_overlay import screen
    mon = (0, 0, 2560, 1440)
    assert not screen.is_game_window(mon, mon, "Windows.UI.Core.CoreWindow", 5, 1)
    assert screen.is_game_window(mon, mon, "UnityWndClass", 5, 1)
