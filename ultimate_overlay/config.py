"""Configuration: dataclasses with defaults <- config.toml <- config.local.toml (git-ignored, for webhook URLs)."""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class HotkeysConfig:
    toggle: str = "ctrl+alt+o"  # show / hide the overlay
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
    interval_ms: int = 1000  # sampling period while the overlay is visible (nothing is sampled when hidden)
    hwinfo: bool = True  # read CPU temperature etc. from HWiNFO's shared memory when it is running
    top_processes: int = 4  # 0 = do not list processes
    history: int = 60  # points kept for the sparklines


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
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    jarvis: JarvisConfig = field(default_factory=JarvisConfig)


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
    return cfg
