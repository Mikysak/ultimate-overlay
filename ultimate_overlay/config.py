"""Configuration: dataclasses with defaults <- config.toml <- config.local.toml (git-ignored, local overrides)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class HotkeysConfig:
    toggle: str = "ctrl+shift+o"  # show / hide the overlay (registered globally: no other app gets the keys)
    play_pause: str = ""  # optional global hotkeys that work even when the overlay is hidden
    next_track: str = ""
    prev_track: str = ""


@dataclass
class WindowConfig:
    width: int = 460
    side: str = "right"  # "right" | "left" edge of the primary monitor's work area
    margin: int = 12
    start_visible: bool = False
    click_through_in_game: bool = True  # a game in the foreground: the mouse passes through the overlay


@dataclass
class LayoutConfig:
    # "panel" = one combined panel, "sections" = every section its own small lockable window.
    # Switching in the overlay is saved in data/layout.json and wins over this default.
    mode: str = "panel"


@dataclass
class SensorsConfig:
    interval_ms: int = 1000  # sampling period while the overlay is visible (hidden: see AlertsConfig.interval_s)
    hwinfo: bool = True  # read CPU temperature etc. from HWiNFO's shared memory when it is running
    # Scheduled task that starts HWiNFO hidden and elevated (made once by scripts\setup_hwinfo.ps1); the overlay
    # runs it at startup when HWiNFO is not running. "" = never start HWiNFO.
    hwinfo_task: str = "Ultimate Overlay HWiNFO"
    top_processes: int = 4  # 0 = do not list processes
    history: int = 60  # points kept for the sparklines


@dataclass
class AlertsConfig:
    """Hardware health watch. Every limit: 0 = that check is off."""
    enabled: bool = True
    interval_s: float = 5.0  # how often the hardware is checked while the overlay is hidden
    sustain_s: float = 10.0  # a value must stay over its limit this long before the alert is raised
    repeat_min: float = 10.0  # remind again while the problem lasts (0 = tell me only once)
    banner_s: float = 8.0  # how long the notification stays on screen (0 = no banner)
    sound: bool = True
    cpu_temp_warn: float = 88.0
    cpu_temp_crit: float = 95.0
    cpu_power_w: float = 150.0
    cpu_idle_temp: float = 75.0  # this hot while the CPU is under 20 % load = cooling problem
    gpu_temp_warn: float = 83.0
    gpu_temp_crit: float = 0.0  # 0 = the card's own slowdown temperature (else 90)
    gpu_power_w: float = 0.0  # 0 = the card's power limit + 10 %
    gpu_idle_temp: float = 70.0
    fan_stop_temp: float = 70.0  # GPU fan at 0 % above this temperature
    ram_warn: float = 95.0
    ram_crit: float = 98.0
    vram_warn: float = 96.0
    gpu_hot_temp_warn: float = 95.0  # GPU hot spot / memory junction (HWiNFO only; hotter than the core by design)
    gpu_hot_temp_crit: float = 105.0
    drive_temp_warn: float = 65.0
    drive_temp_crit: float = 75.0
    drive_ctrl_temp_warn: float = 85.0  # SSD controller (HWiNFO "Drive Temperature 2/3"): 20-30 °C above the drive
    drive_ctrl_temp_crit: float = 95.0
    board_temp_warn: float = 90.0
    board_temp_crit: float = 105.0
    phone: bool = True  # also send new alerts to the phone through Jarvis (POST /api/notify)
    phone_level: str = "crit"  # "crit" = only critical alerts, "warn" = warnings too
    phone_temps_only: bool = True  # to Jarvis only temperature alerts, not RAM / VRAM fill or power draw
    banner_temps_only: bool = True  # the on-screen alert banner only for temperatures (4. 12. 2026, user's wish)


@dataclass
class ServerConfig:
    """Local status server the voice agent asks for the state of the PC (loopback only)."""
    enabled: bool = True
    port: int = 8766


@dataclass
class JarvisConfig:
    enabled: bool = True  # show the state of the local voice agent when it runs
    url: str = "http://127.0.0.1:8765"
    app_dir: str = ""  # Jarvis project folder; set = button "Open Jarvis" (runs .venv\Scripts\pythonw.exe -m voice_agent app)


@dataclass
class UiConfig:
    # "en" | "cs" | "auto" (auto = the Windows UI language: Czech -> cs, anything else -> en). A language chosen in the
    # overlay is saved in data/layout.json and wins over this default.
    language: str = "en"


@dataclass
class CounterConfig:
    """The always-visible in-game mini counter (FPS / RFPS / 1 % low from PresentMon; optional temperatures, GPU load, clock)."""
    enabled: bool = False  # toggled by `hotkey`; the choice made in the overlay is saved in data/layout.json
    hotkey: str = "ctrl+shift+f"  # toggles only the counter; "" = no hotkey
    corner: str = "top-left"  # top-left | top-right | bottom-left | bottom-right (of the monitor of the game)
    items: list = field(default_factory=lambda: ["fps", "rfps", "fps_low"])
    opacity: float = 0.85  # 0.2 - 1.0
    presentmon_path: str = "tools/presentmon/PresentMon-2.6.1-x64.exe"  # scripts\\get_presentmon.py downloads it
    any_window: bool = False  # also count the FPS of a windowed (not full-monitor) foreground window
    show_tech: bool = True  # name the frame-generation technology next to the label (FPS · DLSS FG + LSFG)


@dataclass
class Config:
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)
    window: WindowConfig = field(default_factory=WindowConfig)
    layout: LayoutConfig = field(default_factory=LayoutConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    sensors: SensorsConfig = field(default_factory=SensorsConfig)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    jarvis: JarvisConfig = field(default_factory=JarvisConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    counter: CounterConfig = field(default_factory=CounterConfig)


def _merge(obj: Any, data: dict, path: str = "") -> None:
    """Apply `data` onto dataclass `obj`; unknown keys are an error (typos must not pass silently)."""
    known = {f.name: f for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"unknown key in the configuration: {path}{key}")
        cur = getattr(obj, key)
        if is_dataclass(cur):
            if not isinstance(value, dict):
                raise ValueError(f"{path}{key} must be a table")
            _merge(cur, value, f"{path}{key}.")
        elif isinstance(cur, dict):
            if not isinstance(value, dict):
                raise ValueError(f"{path}{key} must be a table")
            cur.update({str(k): v for k, v in value.items()})
        else:
            setattr(obj, key, value)


def load(path: str | Path | None = None, local: str | Path | None = None) -> Config:
    import tomli

    cfg = Config()
    main = Path(path) if path else ROOT / "config.toml"
    extra = Path(local) if local else main.with_name("config.local.toml")
    for p in (main, extra):
        if p.is_file():
            with p.open("rb") as f:
                data = tomli.load(f)
            if "discord" in data:  # the Discord section was removed: an old file must still load
                data.pop("discord")
                log.info("Section [discord] in %s is ignored (the overlay no longer has Discord).", p.name)
            _merge(cfg, data)
    if cfg.window.side not in ("right", "left"):
        raise ValueError("window.side must be 'right' or 'left'")
    if cfg.layout.mode not in ("panel", "sections"):
        raise ValueError("layout.mode must be 'panel' or 'sections'")
    from .i18n import choices

    if cfg.ui.language not in choices():
        log.warning("ui.language %r is not one of %s - using 'en'.", cfg.ui.language, choices())
        cfg.ui.language = "en"
    cfg.sensors.interval_ms = max(250, int(cfg.sensors.interval_ms))
    a = cfg.alerts
    for f in fields(a):
        if f.name not in ("enabled", "sound", "phone", "phone_level", "phone_temps_only", "banner_temps_only"):
            value = getattr(a, f.name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"alerts.{f.name} must be a non-negative number")
    a.interval_s = max(2.0, float(a.interval_s))
    if a.phone_level not in ("crit", "warn"):
        raise ValueError("alerts.phone_level must be 'crit' or 'warn'")
    if not isinstance(cfg.server.port, int) or isinstance(cfg.server.port, bool) or not 0 <= cfg.server.port <= 65535:
        raise ValueError("server.port must be a number 0-65535")
    _check_counter(cfg)
    return cfg


def _check_counter(cfg: Config) -> None:
    from .counter import CORNERS, ITEMS, valid_items
    from .hotkeys import parse_hotkey

    c = cfg.counter
    if c.corner not in CORNERS:
        raise ValueError(f"counter.corner must be one of {', '.join(CORNERS)}")
    items = valid_items(c.items)
    if items is None:
        raise ValueError(f"counter.items must be a list of: {', '.join(ITEMS)}")
    c.items = items
    if isinstance(c.opacity, bool) or not isinstance(c.opacity, (int, float)) or not 0.2 <= c.opacity <= 1.0:
        raise ValueError("counter.opacity must be a number from 0.2 to 1.0")
    if not isinstance(c.enabled, bool) or not isinstance(c.any_window, bool) or not isinstance(c.show_tech, bool):
        raise ValueError("counter.enabled, counter.any_window and counter.show_tech must be true or false")
    if not isinstance(c.presentmon_path, str) or not c.presentmon_path.strip():
        raise ValueError("counter.presentmon_path must be a path")
    if not isinstance(c.hotkey, str):
        raise ValueError("counter.hotkey must be text")
    if c.hotkey.strip():
        parse_hotkey(c.hotkey)  # ValueError on an unknown key
        if c.hotkey.strip().lower() == cfg.hotkeys.toggle.strip().lower():
            raise ValueError("counter.hotkey must differ from hotkeys.toggle")
