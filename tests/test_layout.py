import json
from types import SimpleNamespace

from ultimate_overlay import config
from ultimate_overlay.app import Api
from ultimate_overlay.layout import (SECTIONS, Layout, clamp_to_monitors, default_flow, valid_mode, valid_section)

MON = [(0, 0, 3440, 1400)]
TWO = [(-1920, 0, 0, 1040), (0, 0, 3440, 1400)]


def test_defaults_and_mode(tmp_path):
    lay = Layout(tmp_path / "l.json").load()  # no file
    assert lay.mode == "panel" and lay.enabled_ids() == list(SECTIONS)
    assert Layout(tmp_path / "l.json", mode="sections").load().mode == "sections"
    assert Layout(tmp_path / "l.json", mode="bogus").mode == "panel"


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "data" / "layout.json"
    lay = Layout(p)
    assert lay.set_rect("media", 100, 200, 420, 250) and lay.set_locked("media", True)
    assert lay.set_enabled("clock", False) and lay.set_mode("sections") and lay.save()
    again = Layout(p).load()
    assert again.mode == "sections"
    m = again.sections["media"]
    assert (m.x, m.y, m.w, m.h, m.locked, m.enabled) == (100, 200, 420, 250, True, True)
    assert "clock" not in again.enabled_ids() and again.is_locked("media")


def test_file_overrides_configured_mode_and_survives_garbage(tmp_path):
    p = tmp_path / "l.json"
    p.write_text("{not json", encoding="utf-8")
    assert Layout(p, mode="sections").load().mode == "sections"
    p.write_text(json.dumps({"mode": "panel", "sections": {"media": {"x": "a", "y": 1, "locked": "yes", "w": 5},
                                                              "evil": {"x": 1}, "clock": 7}}), encoding="utf-8")
    lay = Layout(p, mode="sections").load()
    assert lay.mode == "panel"
    st = lay.sections["media"]
    assert st.x is None and st.locked is False and st.w == 0  # bad values dropped
    assert "evil" not in lay.sections and lay.sections["clock"].enabled


def test_unknown_section_and_values_refused(tmp_path):
    lay = Layout(tmp_path / "l.json")
    assert not lay.set_locked("nope", True) and not lay.set_enabled("../x", True)
    assert not lay.set_locked("media", "yes") and not lay.set_mode("floating")
    assert not lay.set_rect("nope", 0, 0, 300, 300) and not lay.set_rect("media", 0, 0, 10, 10)
    assert valid_section("media") == "media" and valid_section("x") is None and valid_section(None) is None
    assert valid_section(["media"]) is None and valid_mode("sections") == "sections" and valid_mode(1) is None


def test_lock_state_persists(tmp_path):
    p = tmp_path / "l.json"
    lay = Layout(p)
    lay.set_locked("jarvis", True)
    lay.save()
    assert Layout(p).load().is_locked("jarvis") and not Layout(p).load().is_locked("media")
    lay.set_locked("jarvis", False)
    lay.save()
    assert not Layout(p).load().is_locked("jarvis")


def test_clamp_inside_stays():
    assert clamp_to_monitors((100, 100, 400, 300), MON) == (100, 100, 400, 300)


def test_clamp_unplugged_monitor():
    # saved on the second (now missing) monitor to the right: pulled onto the remaining one
    assert clamp_to_monitors((4000, 100, 400, 300), MON) == (3040, 100, 400, 300)
    assert clamp_to_monitors((-1500, 100, 400, 300), MON) == (0, 100, 400, 300)
    assert clamp_to_monitors((100, 5000, 400, 300), MON) == (100, 1100, 400, 300)


def test_clamp_picks_overlapping_monitor_and_shrinks():
    assert clamp_to_monitors((-1800, 50, 400, 300), TWO) == (-1800, 50, 400, 300)
    x, y, w, h = clamp_to_monitors((10, -50, 5000, 3000), MON)
    assert (x, y, w, h) == (0, 0, 3440, 1400)
    assert clamp_to_monitors((-500, 900, 400, 300), TWO)[1] == 740  # left monitor is only 1040 high


def test_default_flow_stacks_then_new_column():
    ids = ["a", "b", "c"]
    sizes = {"a": (400, 600), "b": (400, 600), "c": (300, 600)}
    pos = default_flow(ids, sizes, (0, 0, 2000, 1400), margin=10, gap=10)
    assert pos["a"] == (1590, 10) and pos["b"] == (1590, 620)
    assert pos["c"][1] == 10 and pos["c"][0] < 1590 - 300 + 1  # next column to the left


def test_plan_uses_saved_clamped_and_default_for_new(tmp_path):
    lay = Layout(tmp_path / "l.json")
    lay.set_rect("media", 9000, 10, 420, 250)
    lay.set_enabled("sensors", False)
    plan = lay.plan(MON, MON[0])
    assert "sensors" not in plan and plan["media"] == (3020, 10, 420, 250)
    assert all(r[0] >= 0 and r[0] + r[2] <= 3440 and r[1] >= 0 for r in plan.values())
    assert set(plan) == set(lay.enabled_ids())


def test_config_layout_mode(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[layout]\nmode = "sections"\n', encoding="utf-8")
    assert config.load(p, tmp_path / "none.toml").layout.mode == "sections"
    assert config.load(tmp_path / "none.toml", tmp_path / "none2.toml").layout.mode == "panel"
    p.write_text('[layout]\nmode = "grid"\n', encoding="utf-8")
    try:
        config.load(p, tmp_path / "none.toml")
        raise AssertionError("bad mode accepted")
    except ValueError:
        pass


class _Ctl:
    def __init__(self, lay):
        self.layout, self.banner, self.failed_hotkeys = lay, None, []
        self.calls = []

    def counter_info(self):
        return {}

    def switch_mode(self, mode):
        self.calls.append(mode)
        return self.layout.set_mode(mode)

    def lock_section(self, s, v):
        return self.layout.set_locked(s, v)

    def enable_section(self, s, v):
        return self.layout.set_enabled(s, v)

    def health_snapshot(self):
        return None

    def language_setting(self):
        return "en"


def _api(tmp_path):
    ctl = _Ctl(Layout(tmp_path / "l.json"))
    sampler = SimpleNamespace(latest=lambda: {})
    poller = SimpleNamespace(state=lambda: {}, kick=SimpleNamespace(set=lambda: None))
    return Api(config.Config(), sampler, None, poller, ctl), ctl


def test_api_init_refuses_unknown_section(tmp_path):
    api, _ = _api(tmp_path)
    assert api.init("secrets") == {"error": "unknown section"}
    assert api.init("<script>") == {"error": "unknown section"}
    assert api.init(5) == {"error": "unknown section"}
    assert api.init("media")["section"] == "media" and api.init()["section"] is None


def test_api_mode_and_lock(tmp_path):
    api, ctl = _api(tmp_path)
    assert api.layout_mode("grid")["ok"] is False and ctl.calls == []
    assert api.layout_mode("sections")["ok"] is True and ctl.layout.mode == "sections"
    assert api.section_lock("media", True) == {"ok": True, "locked": True}
    assert api.section_lock("nope", True)["ok"] is False and api.section_lock("media", "x")["ok"] is False
    assert api.section_enable("clock", False)["ok"] and "clock" not in ctl.layout.enabled_ids()
    assert api.section_enable("discord", True)["ok"] is False
    assert api.section_enable("zzz", True)["ok"] is False


def test_api_snapshot_is_shared_between_windows(tmp_path):
    api, _ = _api(tmp_path)
    assert api.snapshot() is api.snapshot()  # one snapshot for all windows asking within a moment


def test_widget_api_knows_its_section_and_shares_the_cache():
    """A widget window gets its section from its API copy (a "?section=" file URL was not found by WebView2)."""
    import threading
    from ultimate_overlay.app import Api
    a = Api.__new__(Api)
    a._section, a._snap_lock, a._snap_box = None, threading.Lock(), {"v": (0.0, {})}
    b = a.for_section("media")
    assert a.my_section() is None and b.my_section() == "media"
    assert b._snap_box is a._snap_box and b._snap_lock is a._snap_lock


# --- discord removed ---------------------------------------------------------------------------------

def test_discord_is_not_a_section_and_old_layout_files_load(tmp_path):
    assert "discord" not in SECTIONS and valid_section("discord") is None
    p = tmp_path / "l.json"
    p.write_text(json.dumps({"mode": "sections", "sections": {"discord": {"x": 5, "y": 5, "w": 400, "h": 300},
                                                                 "media": {"x": 1, "y": 2, "w": 420, "h": 250}}}),
                 encoding="utf-8")
    lay = Layout(p).load()
    assert "discord" not in lay.sections and lay.sections["media"].x == 1
    assert lay.save() and "discord" not in json.loads(p.read_text(encoding="utf-8"))["sections"]


# --- fit ---------------------------------------------------------------------------------------------

def test_clamp_fit_validates_and_clamps():
    from ultimate_overlay.layout import MIN_H, clamp_fit
    assert clamp_fit(250.2) == 251 and clamp_fit(250) == 250
    assert clamp_fit(1) == MIN_H and clamp_fit(-50) == MIN_H
    assert clamp_fit(99999) == 10_000 and clamp_fit(5000, 1300) == 1300
    for bad in (True, None, "300", float("nan"), float("inf"), [1], {"h": 1}):
        assert clamp_fit(bad) is None


def test_fit_rect_keeps_width_and_place_and_stays_on_the_monitor():
    from ultimate_overlay.layout import fit_rect
    assert fit_rect((100, 50, 420, 640), 300, MON) == (100, 50, 420, 300)  # shrinks, place and width stay
    assert fit_rect((100, 50, 420, 200), 500, MON) == (100, 50, 420, 500)  # grows
    assert fit_rect((100, 1300, 420, 90), 500, MON) == (100, 900, 420, 500)  # would leave the screen: moved up
    assert fit_rect((100, 0, 420, 90), 5000, MON) == (100, 0, 420, 1400)  # taller than the work area: shortened
    assert fit_rect((100, 50, 420, 200), "x", MON) is None and fit_rect((0, 0, 420, 200), True, MON) is None


def test_fitted_height_is_persisted(tmp_path):
    p = tmp_path / "l.json"
    lay = Layout(p)
    assert lay.set_height("health", 123.4) and not lay.set_height("health", 124)  # second: unchanged
    assert not lay.set_height("nope", 100) and not lay.set_height("health", "x")
    assert lay.set_panel_height(700) and lay.save()
    again = Layout(p).load()
    assert again.size("health") == (SECTIONS["health"].w, 124) and again.panel_h == 700
    assert again.sections["health"].x is None  # the place was not invented by a fit
    assert Layout(p).load().set_height("clock", 60)  # a clock-sized widget is allowed


def test_api_fit_validates_and_delegates(tmp_path):
    api, ctl = _api(tmp_path)
    calls = []
    ctl.fit_window = lambda section, h: calls.append((section, h)) or True
    assert api.fit("x") == {"ok": False} and api.fit(True) == {"ok": False} and calls == []
    assert api.fit(321) == {"ok": True} and calls == [(None, 321)]
    assert api.for_section("media").fit(100.5) == {"ok": True} and calls[-1] == ("media", 100.5)


def test_page_has_no_scrollbars_discord_or_classname_overwrite():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "ultimate_overlay" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "overflow-y:auto" not in html and "overflow:auto" not in html and "overflow:scroll" not in html
    assert "discord" not in html.lower()
    # the health card is found by a widget through the class "sec-match": renderHealth must not overwrite className
    assert 'card.className' not in html and "classList" in html
    assert 'id="health" data-sec="health" hidden' not in html


# --- jarvis power button -----------------------------------------------------------------------------

def test_power_target_mapping():
    from ultimate_overlay.jarvis import power_target
    assert power_target({"running": True, "mode": "off"}) == "full"
    assert power_target({"running": True, "mode": "full"}) == "off"
    assert power_target({"running": True, "mode": "game"}) == "off"
    assert power_target({"running": False}) is None
    assert power_target({"running": True, "mode": "full", "switching": True}) is None


def test_api_jarvis_power_sends_the_opposite_mode(tmp_path, monkeypatch):
    from ultimate_overlay import app, jarvis
    api, _ = _api(tmp_path)
    sent = []
    monkeypatch.setattr(jarvis, "send_command", lambda url, kind, value=None: sent.append((kind, value)) or {"ok": True})
    for status, want in (({"running": True, "mode": "off"}, "full"), ({"running": True, "mode": "game"}, "off")):
        monkeypatch.setattr(app, "jarvis_status", lambda url, st=status: st)
        assert api.jarvis_power() == {"ok": True} and sent[-1] == ("mode", want)
    n = len(sent)
    monkeypatch.setattr(app, "jarvis_status", lambda url: {"running": False})
    assert api.jarvis_power()["ok"] is False and len(sent) == n  # nothing sent when Jarvis does not run
