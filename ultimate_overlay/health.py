"""Hardware health: turns sensor samples into alerts. Pure logic – no I/O, no clock of its own.

`collect` builds one `Check` per watched quantity from a sensor sample; `HealthMonitor.update` debounces them
(a value must stay over its limit for a while, and well under it before the alert clears) and returns the events
worth telling the user about.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from .i18n import t

OK, WARN, CRIT = 0, 1, 2
LEVEL_NAMES = {OK: "ok", WARN: "warn", CRIT: "crit"}


@dataclass
class Check:
    key: str  # stable identity of the watched quantity
    title: str  # "RTX 5070: temperature"
    value: float | None = None
    unit: str = ""
    warn: float | None = None
    crit: float | None = None
    hysteresis: float = 0.0  # how far under the limit the value must drop before the alert may clear
    level: int | None = None  # explicit level for checks that are not a plain threshold
    text: str = ""  # explicit message for those
    sustain_s: float | None = None  # overrides the monitor's default
    group: str = ""  # what the "watching" line in the UI calls it


def level_of(check: Check, current: int = OK) -> int:
    """Level of one reading; `current` is the confirmed level (hysteresis keeps it from flapping)."""
    if check.level is not None:
        return check.level
    v = check.value
    if v is None:
        return OK
    if check.crit and (v >= check.crit or (current >= CRIT and v >= check.crit - check.hysteresis)):
        return CRIT
    if check.warn and (v >= check.warn or (current >= WARN and v >= check.warn - check.hysteresis)):
        return WARN
    return OK


def describe(check: Check, level: int) -> str:
    if check.text:
        return check.text
    if check.value is None:
        return check.title
    limit = check.crit if (level >= CRIT and check.crit) else check.warn
    out = f"{check.title} {check.value:g} {check.unit}".rstrip()
    return f"{out} {t('health.limit', limit=format(limit, 'g'), unit=check.unit)}" if limit else out


def short_name(name: str) -> str:
    """'NVIDIA GeForce RTX 5070' -> 'RTX 5070'."""
    for junk in ("NVIDIA ", "GeForce ", "AMD ", "Intel(R) ", "(TM)", "(R)"):
        name = name.replace(junk, "")
    return " ".join(name.split()) or t("health.gpu.default_name")


def collect(sample: dict[str, Any], a: Any) -> tuple[list[Check], list[str]]:
    """Checks for one sensor sample and the list of things that cannot be watched right now.
    `a` is `config.AlertsConfig`; a limit of 0 switches that check off."""
    checks: list[Check] = []
    missing: list[str] = []
    cpu = sample.get("cpu") or {}
    temp, load = cpu.get("temp_c"), cpu.get("percent")
    if temp is None:
        missing.append(t("health.missing.cpu_temp"))
    else:
        if a.cpu_temp_warn or a.cpu_temp_crit:
            checks.append(Check("cpu.temp", t("health.cpu.temp"), round(temp), "°C", a.cpu_temp_warn or None,
                                a.cpu_temp_crit or None, 3, group=t("health.group.cpu_temp")))
        if a.cpu_idle_temp and load is not None:
            hot_idle = temp >= a.cpu_idle_temp and load < 20
            checks.append(Check("cpu.idle_heat", t("health.cpu.idle_title"), level=WARN if hot_idle else OK,
                                text=t("health.cpu.idle_text", temp=f"{temp:.0f}", load=f"{load:.0f}"),
                                sustain_s=60))
    if cpu.get("power_w") is not None and a.cpu_power_w:
        checks.append(Check("cpu.power", t("health.cpu.power"), cpu["power_w"], "W", a.cpu_power_w, None, 10,
                            group=t("health.group.cpu_power")))
    ram = sample.get("ram") or {}
    if ram.get("percent") is not None and (a.ram_warn or a.ram_crit):
        checks.append(Check("ram", t("health.ram"), round(ram["percent"]), "%", a.ram_warn or None,
                            a.ram_crit or None, 3, group=t("health.group.ram")))

    for g in sample.get("gpus") or []:
        name = short_name(str(g.get("name") or ""))
        key = "gpu." + name
        temp_c, pct = g.get("temp_c"), g.get("percent")
        if temp_c is not None:
            crit = a.gpu_temp_crit or g.get("temp_limit_c") or 90
            warn = min(a.gpu_temp_warn, crit - 3) if a.gpu_temp_warn else None
            checks.append(Check(key + ".temp", t("health.gpu.temp", name=name), temp_c, "°C", warn, crit, 3,
                                group=t("health.group.gpu_temp")))
            if a.gpu_idle_temp and pct is not None:
                hot_idle = temp_c >= a.gpu_idle_temp and pct < 15
                checks.append(Check(key + ".idle_heat", t("health.gpu.idle_title", name=name), level=WARN if hot_idle else OK,
                                    text=t("health.gpu.idle_text", name=name, temp=f"{temp_c:.0f}", load=f"{pct:.0f}"),
                                    sustain_s=60))
            if a.fan_stop_temp and g.get("fan_percent") is not None:
                stopped = g["fan_percent"] == 0 and temp_c >= a.fan_stop_temp
                checks.append(Check(key + ".fan", t("health.gpu.fan_title", name=name), level=WARN if stopped else OK,
                                    text=t("health.gpu.fan_text", name=name, temp=f"{temp_c:.0f}"), sustain_s=20))
        hot = [("hotspot", t("sensor.hotspot"), g.get("hotspot_c"))] if g.get("hotspot_c") is not None else []
        # the key uses the sensor's stable id, never its (translated) display name
        hot += [(x.get("id") or x["name"], x["name"], x["temp_c"]) for x in g.get("extra_temps") or []]
        for slot, label, value in hot:
            if a.gpu_hot_temp_warn or a.gpu_hot_temp_crit:
                checks.append(Check(f"{key}.{slot}", t("health.gpu.sensor", name=name, label=label), round(value), "°C",
                                    a.gpu_hot_temp_warn or None, a.gpu_hot_temp_crit or None, 3,
                                    group=t("health.group.gpu_other")))
        if g.get("power_w") is not None:
            limit = a.gpu_power_w or (round(g["power_limit_w"] * 1.1) if g.get("power_limit_w") else 0)
            if limit:
                checks.append(Check(key + ".power", t("health.gpu.power", name=name), g["power_w"], "W", limit, None, 15,
                                    group=t("health.group.gpu_power")))
        if a.vram_warn and g.get("mem_used_mb") is not None and (g.get("mem_total_mb") or 0) >= 2048:
            used = round(g["mem_used_mb"] / g["mem_total_mb"] * 100)
            checks.append(Check(key + ".vram", t("health.gpu.vram", name=name), used, "%", a.vram_warn, None, 2,
                                group=t("health.group.vram")))
        if "throttle" in g:
            reasons = g.get("throttle") or []  # stable ids (sensors.gpu.THROTTLE_BITS), shown translated
            thermal = any(str(r).startswith("temp") for r in reasons)
            shown = ", ".join(t("throttle." + str(r)) for r in reasons)
            checks.append(Check(key + ".throttle", t("health.gpu.throttle_title", name=name),
                                level=(CRIT if thermal else WARN) if reasons else OK,
                                text=t("health.gpu.throttle_text", name=name, reasons=shown), sustain_s=5))

    limits = {"drive": (a.drive_temp_warn, a.drive_temp_crit, t("health.group.drive_temps")),
              "drive_ctrl": (a.drive_ctrl_temp_warn, a.drive_ctrl_temp_crit, t("health.group.drive_ctrl")),
              "gpu": (a.gpu_hot_temp_warn, a.gpu_hot_temp_crit, t("health.group.gpu_other"))}
    for x in sample.get("temps") or []:
        warn, crit, group = limits.get(x.get("kind"), (a.board_temp_warn, a.board_temp_crit, t("health.group.board_temps")))
        if warn or crit:
            checks.append(Check("temp." + str(x.get("id") or x["name"]), t("health.temp_title", name=x["name"]), x["temp_c"], "°C", warn or None,
                                crit or None, 3, group=group))
    return checks, missing


@dataclass
class _State:
    level: int = OK
    text: str = ""
    since: float = 0.0  # wall clock, for the UI
    rise_since: float | None = None
    fall_since: float | None = None
    notified_at: float = 0.0


class HealthMonitor:
    """Debounced alert state. `update` takes monotonic `now`; `wall` supplies timestamps shown to the user."""

    def __init__(self, sustain_s: float = 10.0, clear_s: float = 15.0, repeat_s: float = 600.0, history: int = 20,
                 wall: Callable[[], float] = time.time, on_event: Callable[[dict], None] | None = None) -> None:
        self.on_event = on_event  # every event, also the ones that are not worth a notification (for the log)
        self.sustain_s, self.clear_s, self.repeat_s = float(sustain_s), float(clear_s), float(repeat_s)
        self._wall = wall
        self._lock = threading.Lock()  # updated by the sampler thread, read by the UI
        self._states: dict[str, _State] = {}
        self._events: deque = deque(maxlen=history)
        self._watched: list[str] = []
        self._missing: list[str] = []

    def _event(self, kind: str, key: str, level: int, text: str) -> dict:
        ev = {"t": self._wall(), "kind": kind, "key": key, "level": LEVEL_NAMES[level], "text": text}
        self._events.append(ev)
        if self.on_event is not None:
            self.on_event(ev)
        return ev

    def update(self, checks: list[Check], now: float, missing: list[str] | None = None,
               partial: bool = False) -> list[dict]:
        """Feed one round of checks; returns the events to notify about (new, worse or reminded alerts).
        `partial` = a light sample: quantities it does not cover keep their state instead of being dropped."""
        with self._lock:
            return self._update(checks, now, missing, partial)

    def _update(self, checks: list[Check], now: float, missing: list[str] | None, partial: bool) -> list[dict]:
        notify: list[dict] = []
        seen = set()
        for c in checks:
            seen.add(c.key)
            st = self._states.setdefault(c.key, _State())
            raw = level_of(c, st.level)
            if raw > st.level:
                st.fall_since = None
                if st.rise_since is None:
                    st.rise_since = now
                sustain = self.sustain_s if c.sustain_s is None else c.sustain_s
                if now - st.rise_since >= sustain:
                    if st.level == OK:
                        st.since = self._wall()
                    st.level, st.rise_since, st.notified_at = raw, None, now
                    st.text = describe(c, raw)
                    notify.append(self._event("raised", c.key, raw, st.text))
            elif raw < st.level:
                st.rise_since = None
                if st.fall_since is None:
                    st.fall_since = now
                if now - st.fall_since >= self.clear_s:
                    st.level, st.fall_since = raw, None
                    if raw == OK:
                        self._event("cleared", c.key, OK, t("health.cleared", title=c.title.rstrip(":")))
                    else:
                        st.text = describe(c, raw)
            else:
                st.rise_since = st.fall_since = None
                if st.level:
                    st.text = describe(c, st.level)  # keep the shown value current
                    if self.repeat_s and now - st.notified_at >= self.repeat_s:
                        st.notified_at = now
                        notify.append(self._event("reminder", c.key, st.level, st.text))
        if partial:
            return notify
        for key in [k for k in self._states if k not in seen]:  # the sensor went away
            if self._states[key].level:
                self._event("cleared", key, OK, t("health.gone", text=self._states[key].text))
            del self._states[key]
        self._watched = sorted({c.group for c in checks if c.group})
        self._missing = list(missing or [])
        return notify

    def active(self) -> list[dict]:
        rows = [{"key": k, "level": LEVEL_NAMES[s.level], "text": s.text, "since": s.since}
                for k, s in self._states.items() if s.level]
        return sorted(rows, key=lambda r: (r["level"] != "crit", r["since"]))

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot()

    def _snapshot(self) -> dict:
        active = self.active()
        status = "crit" if any(r["level"] == "crit" for r in active) else "warn" if active else "ok"
        return {"status": status, "active": active, "events": list(self._events)[-6:][::-1],
                "watched": list(self._watched), "missing": list(self._missing)}
