"""Hardware health: checks built from a sample, debounce / hysteresis / reminders, notification payload."""
import pytest

from ultimate_overlay import config as cfgmod
from ultimate_overlay import health
from ultimate_overlay.banner import MAX_LINES, banner_height, banner_payload, banner_position
from ultimate_overlay.config import AlertsConfig
from ultimate_overlay.health import CRIT, OK, WARN, Check, HealthMonitor, collect, level_of
from ultimate_overlay.sensors.gpu import throttle_reasons

RTX = {"name": "NVIDIA GeForce RTX 5070", "vendor": "NVIDIA", "percent": 99.0, "mem_used_mb": 9000,
       "mem_total_mb": 12227, "temp_c": 70, "power_w": 220, "fan_percent": 60, "temp_limit_c": 87,
       "power_limit_w": 250, "throttle": []}


def sample(**gpu):
    return {"cpu": {"percent": 50.0, "temp_c": 60.0, "power_w": 80}, "ram": {"percent": 40.0},
            "gpus": [dict(RTX, **gpu)]}


def levels(s, a=None):
    checks, _missing = collect(s, a or AlertsConfig())
    return {c.key: level_of(c) for c in checks}


# --- level_of / describe ---------------------------------------------------------------------------

def test_level_of_thresholds_and_hysteresis():
    c = Check("k", "T", 84, "°C", warn=83, crit=87, hysteresis=3)
    assert level_of(c) == WARN
    c.value = 87
    assert level_of(c) == CRIT
    c.value = 85
    assert level_of(c, OK) == WARN and level_of(c, CRIT) == CRIT  # stays critical until it drops under 84
    c.value = 81
    assert level_of(c, OK) == OK and level_of(c, WARN) == WARN  # stays a warning until it drops under 80
    c.value = 79
    assert level_of(c, WARN) == OK
    assert level_of(Check("k", "T", None, warn=1)) == OK
    assert level_of(Check("k", "T", level=WARN)) == WARN


def test_describe_names_the_limit_that_was_crossed():
    c = Check("k", "RTX 5070: teplota", 88, "°C", warn=83, crit=87)
    assert health.describe(c, CRIT) == "RTX 5070: teplota 88 °C (limit 87 °C)"
    assert health.describe(c, WARN) == "RTX 5070: teplota 88 °C (limit 83 °C)"
    assert health.describe(Check("k", "T", level=WARN, text="vlastní text"), WARN) == "vlastní text"


def test_short_name():
    assert health.short_name("NVIDIA GeForce RTX 5070") == "RTX 5070"
    assert health.short_name("AMD Radeon(TM) Graphics") == "Radeon Graphics"
    assert health.short_name("") == "Grafika"


# --- collect ---------------------------------------------------------------------------------------

def test_healthy_sample_raises_nothing_and_lists_what_is_watched():
    checks, missing = collect(sample(), AlertsConfig())
    assert missing == [] and all(level_of(c) == OK for c in checks)
    assert {c.group for c in checks if c.group} == {"teplota procesoru", "příkon procesoru", "RAM", "teplota grafiky",
                                                    "příkon grafiky", "VRAM"}


def test_gpu_limits_come_from_the_card_unless_configured():
    by = {c.key: c for c in collect(sample(), AlertsConfig())[0]}
    assert (by["gpu.RTX 5070.temp"].warn, by["gpu.RTX 5070.temp"].crit) == (83, 87)
    assert by["gpu.RTX 5070.power"].warn == 275  # the card's 250 W limit + 10 %
    by = {c.key: c for c in collect(sample(), AlertsConfig(gpu_temp_crit=80, gpu_power_w=200))[0]}
    assert (by["gpu.RTX 5070.temp"].warn, by["gpu.RTX 5070.temp"].crit) == (77, 80)  # warning stays under critical
    assert by["gpu.RTX 5070.power"].warn == 200
    card = dict(RTX, temp_limit_c=None, power_limit_w=None)
    by = {c.key: c for c in collect({"gpus": [card]}, AlertsConfig())[0]}
    assert by["gpu.RTX 5070.temp"].crit == 90 and "gpu.RTX 5070.power" not in by


def test_temperature_power_memory_levels():
    assert levels(sample(temp_c=84))["gpu.RTX 5070.temp"] == WARN
    assert levels(sample(temp_c=87))["gpu.RTX 5070.temp"] == CRIT
    assert levels(sample(power_w=280))["gpu.RTX 5070.power"] == WARN
    assert levels(sample(mem_used_mb=11900))["gpu.RTX 5070.vram"] == WARN
    s = sample()
    s["cpu"].update(temp_c=96.0, power_w=160)
    s["ram"]["percent"] = 98.5
    got = levels(s)
    assert got["cpu.temp"] == CRIT and got["cpu.power"] == WARN and got["ram"] == CRIT


def test_gpu_hot_spot_and_extra_sensors_have_their_own_limits():
    by = {c.key: c for c in collect(sample(hotspot_c=96.4, extra_temps=[{"name": "čidlo 2", "temp_c": 80.0}]),
                                    AlertsConfig())[0]}
    assert level_of(by["gpu.RTX 5070.hotspot"]) == WARN and by["gpu.RTX 5070.hotspot"].value == 96
    assert level_of(by["gpu.RTX 5070.čidlo 2"]) == OK and by["gpu.RTX 5070.hotspot"].group == "další čidla grafiky"
    assert levels(sample(hotspot_c=106.0))["gpu.RTX 5070.hotspot"] == CRIT
    assert "gpu.RTX 5070.hotspot" not in levels(sample())  # the card does not report it: nothing to watch
    off = AlertsConfig(gpu_hot_temp_warn=0, gpu_hot_temp_crit=0)
    assert "gpu.RTX 5070.hotspot" not in levels(sample(hotspot_c=120.0), off)


def test_cooling_anomalies():
    assert levels(sample(temp_c=75, percent=5.0))["gpu.RTX 5070.idle_heat"] == WARN  # hot without load
    assert levels(sample(temp_c=75, percent=90.0))["gpu.RTX 5070.idle_heat"] == OK
    assert levels(sample(temp_c=75, fan_percent=0))["gpu.RTX 5070.fan"] == WARN  # fan stopped while hot
    assert levels(sample(temp_c=50, fan_percent=0))["gpu.RTX 5070.fan"] == OK  # zero-RPM mode is fine when cool
    s = sample()
    s["cpu"].update(temp_c=80.0, percent=5.0)
    assert levels(s)["cpu.idle_heat"] == WARN
    msg = [c.text for c in collect(s, AlertsConfig())[0] if c.key == "cpu.idle_heat"][0]
    assert "80 °C" in msg and "5 %" in msg


def test_throttling_is_reported_with_its_reason():
    assert throttle_reasons(0x0) == [] and throttle_reasons(0x1 | 0x4) == []  # idle / power cap are normal
    assert throttle_reasons(0x40) == ["teplota (hardware)"]
    assert throttle_reasons(0x80 | 0x20) == ["teplota (software)", "napájení (power brake)"]
    by = {c.key: c for c in collect(sample(throttle=["teplota (hardware)"]), AlertsConfig())[0]}
    assert level_of(by["gpu.RTX 5070.throttle"]) == CRIT and "teplota" in by["gpu.RTX 5070.throttle"].text
    assert levels(sample(throttle=["napájení (power brake)"]))["gpu.RTX 5070.throttle"] == WARN


def test_missing_cpu_temperature_small_adapters_and_zero_limits():
    s = {"cpu": {"percent": 3.0, "temp_c": None}, "ram": {"percent": 50.0},
         "gpus": [{"name": "AMD Radeon(TM) Graphics", "percent": 3.0, "mem_used_mb": 480, "mem_total_mb": 486,
                   "temp_c": None, "power_w": None, "fan_percent": None}]}
    checks, missing = collect(s, AlertsConfig())
    assert missing == ["teplota procesoru"] and [c.key for c in checks] == ["ram"]  # a full 486 MB iGPU is normal
    off = AlertsConfig(ram_warn=0, ram_crit=0, vram_warn=0, gpu_temp_warn=0, cpu_temp_warn=0, cpu_temp_crit=0,
                       cpu_power_w=0, cpu_idle_temp=0, gpu_idle_temp=0, fan_stop_temp=0)
    keys = [c.key for c in collect(sample(), off)[0]]
    assert keys == ["gpu.RTX 5070.temp", "gpu.RTX 5070.power", "gpu.RTX 5070.throttle"]


def test_hwinfo_temperatures_use_drive_and_board_limits():
    s = {"temps": [{"name": "Samsung SSD 990 PRO", "temp_c": 68, "kind": "drive"},
                   {"name": "VRM MOS", "temp_c": 68, "kind": "board"}]}
    assert levels(s) == {"temp.Samsung SSD 990 PRO": WARN, "temp.VRM MOS": OK}
    hot = {"temps": [{"name": "Grafika: hotspot", "temp_c": 96, "kind": "gpu"},
                     {"name": "Grafika: paměti", "temp_c": 80, "kind": "gpu"}]}
    assert levels(hot) == {"temp.Grafika: hotspot": WARN, "temp.Grafika: paměti": OK}  # own, higher limits
    hot["temps"][0]["temp_c"] = 106
    assert levels(hot)["temp.Grafika: hotspot"] == CRIT


# --- monitor ---------------------------------------------------------------------------------------

def monitor(**kw):
    clock = {"t": 1000.0}
    m = HealthMonitor(sustain_s=10, clear_s=15, repeat_s=600, wall=lambda: clock["t"], **kw)
    return m, clock


def temp(v):
    return [Check("gpu.temp", "RTX 5070: teplota", v, "°C", warn=83, crit=87, hysteresis=3)]


def test_alert_needs_a_sustained_excess_and_clears_only_after_a_calm_period():
    m, _ = monitor()
    assert m.update(temp(90), 0) == [] and m.snapshot()["status"] == "ok"  # a spike is not an alert
    assert m.update(temp(60), 5) == []
    assert m.update(temp(90), 6) == [] and m.update(temp(90), 12) == []  # the spike did not count
    ev = m.update(temp(90), 16)
    assert [e["kind"] for e in ev] == ["raised"] and ev[0]["level"] == "crit"
    assert ev[0]["text"] == "RTX 5070: teplota 90 °C (limit 87 °C)"
    assert m.snapshot()["status"] == "crit" and m.active()[0]["key"] == "gpu.temp"
    assert m.update(temp(85), 20) == [] and m.active()[0]["level"] == "crit"  # hysteresis holds it
    assert m.update(temp(60), 25) == [] and m.active()  # must stay calm for clear_s
    assert m.update(temp(60), 41) == [] and m.active() == []
    snap = m.snapshot()
    assert snap["status"] == "ok" and [e["kind"] for e in snap["events"]] == ["cleared", "raised"]


def test_escalation_reminder_and_shown_value():
    m, _ = monitor()
    m.update(temp(84), 0)
    assert [e["level"] for e in m.update(temp(84), 10)] == ["warn"]
    assert m.update(temp(86), 12) == [] and m.active()[0]["text"].startswith("RTX 5070: teplota 86")  # stays current
    assert m.update(temp(88), 20) == []  # worse, but not yet for long enough
    assert [(e["kind"], e["level"]) for e in m.update(temp(88), 31)] == [("raised", "crit")]
    assert m.update(temp(88), 300) == []
    assert [e["kind"] for e in m.update(temp(88), 640)] == ["reminder"]
    assert m.update(temp(88), 700) == []
    quiet, _ = monitor()
    quiet.repeat_s = 0
    quiet.update(temp(88), 0)
    quiet.update(temp(88), 10)
    assert quiet.update(temp(88), 5000) == []  # repeat_min = 0: tell me only once


def test_per_check_sustain_and_vanished_or_partial_samples():
    m, _ = monitor()
    slow = [Check("idle", "x", level=WARN, text="horké bez zátěže", sustain_s=60)]
    assert m.update(slow, 0) == [] and m.update(slow, 30) == []
    assert [e["text"] for e in m.update(slow, 60)] == ["horké bez zátěže"]
    assert m.update([], 61, partial=True) == [] and m.active()  # a light sample does not cover it: keep the state
    assert m.update([], 62) == [] and m.active() == []  # the sensor is really gone
    assert m.snapshot()["events"][0]["text"].startswith("Údaj už není k dispozici")


def test_snapshot_lists_watched_missing_and_sorts_critical_first():
    seen = []
    m, clock = monitor(on_event=seen.append)
    checks = [Check("a", "A", 5, "%", warn=1, group="RAM"), Check("b", "B", 9, "°C", warn=1, crit=2, group="teplota")]
    m.sustain_s = 0
    m.update(checks[:1], 0, ["teplota procesoru"])
    clock["t"] = 1100.0
    m.update(checks, 1, ["teplota procesoru"])
    snap = m.snapshot()
    assert [a["key"] for a in snap["active"]] == ["b", "a"] and snap["status"] == "crit"
    assert snap["watched"] == ["RAM", "teplota"] and snap["missing"] == ["teplota procesoru"]
    assert [e["key"] for e in seen] == ["a", "b"] and snap["active"][1]["since"] == 1000.0


# --- banner ----------------------------------------------------------------------------------------

def test_banner_payload_and_geometry():
    p = banner_payload([{"level": "warn", "text": "RAM 93 %"}, {"level": "crit", "text": "GPU 90 °C"}])
    assert p["level"] == "crit" and p["title"] == "Hardware: kritický stav" and p["height"] == banner_height(2)
    assert [line["text"] for line in p["lines"]] == ["GPU 90 °C", "RAM 93 %"]
    many = banner_payload([{"level": "warn", "text": f"a{i}"} for i in range(7)])
    assert len(many["lines"]) == MAX_LINES and many["lines"][-1]["text"] == "… a další (4)" and many["level"] == "warn"
    assert banner_height(1) < banner_height(3) and banner_height(99) == banner_height(MAX_LINES)
    assert banner_position((0, 0, 1920, 1040), 440) == (740, 12)
    assert banner_position((1920, 0, 2200, 1040), 440) == (1920, 12)  # narrower than the banner: no negative offset


# --- config ----------------------------------------------------------------------------------------

def test_alerts_config_is_validated(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[alerts]\ninterval_s = 0.5\ngpu_temp_warn = 80\nsound = false\n", encoding="utf-8")
    a = cfgmod.load(p).alerts
    assert a.interval_s == 2.0 and a.gpu_temp_warn == 80 and a.sound is False and a.enabled is True
    for bad in ("cpu_temp_warn = -1", 'ram_warn = "hodně"', "banner_s = true", "nonsense = 1"):
        p.write_text("[alerts]\n" + bad + "\n", encoding="utf-8")
        with pytest.raises(ValueError):
            cfgmod.load(p)
