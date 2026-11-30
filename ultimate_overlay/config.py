"""Configuration: dataclasses with defaults <- config.toml <- config.local.toml (git-ignored, for webhook URLs)."""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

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


@dataclass
class ServerConfig:
    """Local status server the voice agent asks for the state of the PC (loopback only)."""
    enabled: bool = True
    port: int = 8766


@dataclass
class DiscordConfig:
    # Key combinations set in Discord -> Settings -> Keybinds (global). Empty = button hidden.
    mute_keys: str = ""
    deafen_keys: str = ""
    quick_switcher_keys: str = "ctrl+k"
    # name -> webhook URL (https://discord.com/api/webhooks/...). Put real URLs into config.local.toml.
    webhooks: dict[str, str] = field(default_factory=dict)
    quick_messages: list[str] = field(default_factory=lambda: ["brb", "gg", "jdu hrát, kdo se přidá?"])
    username: str = ""  # optional name shown for webhook messages


@dataclass
class JarvisConfig:
    enabled: bool = True  # show the state of the local voice agent when it runs
    url: str = "http://127.0.0.1:8765"


@dataclass
class Config:
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)
    window: WindowConfig = field(default_factory=WindowConfig)
    sensors: SensorsConfig = field(default_factory=SensorsConfig)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    jarvis: JarvisConfig = field(default_factory=JarvisConfig)
    server: ServerConfig = field(default_factory=ServerConfig)


def _merge(obj: Any, data: dict, path: str = "") -> None:
    """Apply `data` onto dataclass `obj`; unknown keys are an error (typos must not pass silently)."""
    known = {f.name: f for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"neznámý klíč v konfiguraci: {path}{key}")
        cur = getattr(obj, key)
        if is_dataclass(cur):
            if not isinstance(value, dict):
                raise ValueError(f"{path}{key} musí být tabulka")
            _merge(cur, value, f"{path}{key}.")
        elif isinstance(cur, dict):
            if not isinstance(value, dict):
                raise ValueError(f"{path}{key} musí být tabulka")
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
                _merge(cfg, tomli.load(f))
    if cfg.window.side not in ("right", "left"):
        raise ValueError("window.side musí být 'right' nebo 'left'")
    cfg.sensors.interval_ms = max(250, int(cfg.sensors.interval_ms))
    a = cfg.alerts
    for f in fields(a):
        if f.name not in ("enabled", "sound", "phone", "phone_level"):
            value = getattr(a, f.name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"alerts.{f.name} musí být nezáporné číslo")
    a.interval_s = max(2.0, float(a.interval_s))
    if a.phone_level not in ("crit", "warn"):
        raise ValueError("alerts.phone_level musí být 'crit' nebo 'warn'")
    if not isinstance(cfg.server.port, int) or isinstance(cfg.server.port, bool) or not 0 <= cfg.server.port <= 65535:
        raise ValueError("server.port musí být číslo 0-65535")
    return cfg
