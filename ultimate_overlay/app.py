"""The overlay window (pywebview / WebView2), its JS API and the background state poller."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .config import Config
from .hotkeys import HotkeyThread, hotkey_label

log = logging.getLogger(__name__)

TITLE = "Ultimate Overlay"
UI_FILE = Path(__file__).resolve().parent / "ui" / "index.html"
MUTEX_NAME = "Local\\UltimateOverlaySingleInstance"


def work_area() -> tuple[int, int, int, int]:  # pragma: no cover - Windows only
    """(left, top, right, bottom) of the primary monitor without the taskbar."""
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return rect.left, rect.top, rect.right, rect.bottom
    u = ctypes.windll.user32
    return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def geometry(area: tuple[int, int, int, int], width: int, side: str, margin: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of a full-height panel docked to one side of `area`."""
    left, top, right, bottom = area
    w = max(320, min(int(width), right - left - 2 * margin))
    h = max(300, bottom - top - 2 * margin)
    x = left + margin if side == "left" else right - margin - w
    return x, top + margin, w, h


def jarvis_status(url: str, opener=None, timeout: float = 0.6) -> dict:
    """State of the local voice agent ({'running': False} when it does not answer). Loopback only."""
    if not url.startswith(("http://127.0.0.1", "http://localhost")):
        return {"running": False}
    try:
        with (opener or urllib.request.urlopen)(url.rstrip("/") + "/api/status", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {"running": True, "mode": data.get("mode"), "llm_ok": bool(data.get("llm_ok")),
                "vision": bool(data.get("vision_loaded")), "switching": bool(data.get("switching"))}
    except Exception:  # noqa: BLE001 - not running / old version
        return {"running": False}


class StatePoller(threading.Thread):
    """Media, volume, Discord and Jarvis state, refreshed only while the overlay is visible."""

    def __init__(self, cfg: Config, media: Any, active: threading.Event) -> None:
        super().__init__(name="state", daemon=True)
        self.cfg, self.media, self.active = cfg, media, active
        self.kick = threading.Event()
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"media": None, "volume": None, "discord_running": False, "jarvis": None}
        self._slow_at = 0.0

    def run(self) -> None:  # pragma: no cover - thread
        from . import discord
        from .media import get_volume

        while True:
            self.active.wait()
            try:
                new: dict[str, Any] = {"media": self.media.snapshot(), "volume": get_volume()}
                now = time.monotonic()
                if now >= self._slow_at:  # things that change rarely
                    self._slow_at = now + 5.0
                    new["discord_running"] = discord.running()
                    if self.cfg.jarvis.enabled:
                        new["jarvis"] = jarvis_status(self.cfg.jarvis.url)
                with self._lock:
                    self._state.update(new)
            except Exception:  # noqa: BLE001
                log.exception("Načtení stavu selhalo")
            self.kick.wait(1.0)
            self.kick.clear()

    def state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)


class Api:
    """Methods callable from the page as `pywebview.api.<name>()`. State lives in underscore attributes
    (pywebview walks public attributes)."""

    def __init__(self, cfg: Config, sampler: Any, media: Any, poller: StatePoller, controller: "Controller") -> None:
        self._cfg, self._sampler, self._media, self._poller, self._ctl = cfg, sampler, media, poller, controller

    def init(self) -> dict:
        d = self._cfg.discord
        return {"hotkey": hotkey_label(self._cfg.hotkeys.toggle),
                "interval_ms": self._cfg.sensors.interval_ms,
                "discord": {"webhooks": list(d.webhooks), "quick": list(d.quick_messages),
                            "mute": bool(d.mute_keys.strip()), "deafen": bool(d.deafen_keys.strip())},
                "jarvis": bool(self._cfg.jarvis.enabled),
                "hotkeys_failed": list(self._ctl.failed_hotkeys)}

    def snapshot(self) -> dict:
        out = self._poller.state()
        out["sensors"] = self._sampler.latest()
        out["time"] = time.strftime("%H:%M")
        out["date"] = time.strftime("%d. %m. %Y")
        return out

    def media(self, command: str) -> bool:
        if command not in ("play_pause", "next", "prev"):
            return False
        ok = self._media.command(command)
        self._poller.kick.set()
        return ok

    def volume(self, level: float) -> dict:
        from .media import set_volume

        out = set_volume(level=level)
        self._poller.kick.set()
        return out

    def mute(self, muted: bool) -> dict:
        from .media import set_volume

        out = set_volume(muted=bool(muted))
        self._poller.kick.set()
        return out

    def discord_open(self) -> dict:
        from . import discord

        if not discord.running():
            return {"ok": False, "message": "Discord neběží."}
        if not discord.find_window():
            return {"ok": False, "message": "Okno Discordu nenalezeno (je jen v oznamovací oblasti?)."}
        self._ctl.hide()  # the overlay must not cover Discord, and must not eat the typed keys
        time.sleep(0.15)
        ok = discord.focus(self._cfg.discord.quick_switcher_keys)
        return {"ok": ok, "message": "" if ok else "Okno Discordu nenalezeno (je jen v oznamovací oblasti?)."}

    def discord_key(self, which: str) -> dict:
        from .hotkeys import send_keys

        spec = {"mute": self._cfg.discord.mute_keys, "deafen": self._cfg.discord.deafen_keys}.get(which, "")
        if not spec.strip():
            return {"ok": False, "message": "Zkratka není nastavená v config.toml."}
        send_keys(spec)
        return {"ok": True, "message": ""}

    def discord_send(self, channel: str, text: str) -> dict:
        from . import discord

        url = self._cfg.discord.webhooks.get(str(channel))
        if not url:
            return {"ok": False, "message": "Neznámý kanál."}
        ok, message = discord.send_webhook(url, str(text), self._cfg.discord.username)
        return {"ok": ok, "message": message}

    def hide(self) -> None:
        self._ctl.hide()

    def quit(self) -> None:
        self._ctl.quit()


class Controller:
    """Owns the window and decides when the background work runs."""

    def __init__(self, cfg: Config) -> None:
        from .media import MediaController
        from .sensors import Sampler

        self.cfg = cfg
        self.visible = False
        self.failed_hotkeys: list[str] = []
        self.window: Any = None
        self.sampler = Sampler(cfg.sensors.interval_ms, cfg.sensors.top_processes, cfg.sensors.hwinfo,
                               cfg.sensors.history)
        self.media = MediaController()
        self.poller = StatePoller(cfg, self.media, self.sampler.active)
        self.api = Api(cfg, self.sampler, self.media, self.poller, self)

    def show(self) -> None:  # pragma: no cover - GUI
        self.visible = True
        self.sampler.active.set()
        self.poller.kick.set()
        self.window.show()
        _bring_to_front(TITLE)
        self._js("window.onShow && window.onShow()")

    def hide(self) -> None:  # pragma: no cover - GUI
        self.visible = False
        self.sampler.active.clear()  # nothing is sampled while hidden: zero cost during a game
        if self.window is not None:
            self.window.hide()

    def quit(self) -> None:  # pragma: no cover - GUI
        self.sampler.active.clear()
        if self.window is not None:
            self.window.destroy()  # ends webview.start(); run() then stops the hotkey thread

    def _js(self, code: str) -> None:  # pragma: no cover
        try:
            self.window.evaluate_js(code)
        except Exception:  # noqa: BLE001
            log.debug("evaluate_js selhal", exc_info=True)

    def on_hotkey(self, name: str) -> None:  # pragma: no cover - GUI
        if name == "toggle":
            self.hide() if self.visible else self.show()
        elif name in ("play_pause", "next_track", "prev_track"):
            self.media.command({"next_track": "next", "prev_track": "prev"}.get(name, name))
            self.poller.kick.set()

    def run(self) -> None:  # pragma: no cover - GUI
        import webview

        cfg = self.cfg
        x, y, w, h = geometry(work_area(), cfg.window.width, cfg.window.side, cfg.window.margin)
        self.window = webview.create_window(
            TITLE, url=UI_FILE.as_uri(), width=w, height=h, x=x, y=y, frameless=True, easy_drag=False,
            on_top=True, transparent=True, resizable=False, hidden=True, js_api=self.api)
        keys = {"toggle": cfg.hotkeys.toggle, "play_pause": cfg.hotkeys.play_pause,
                "next_track": cfg.hotkeys.next_track, "prev_track": cfg.hotkeys.prev_track}
        hk = HotkeyThread(keys, self.on_hotkey)
        hk.start()
        hk.ready.wait(3.0)
        self.failed_hotkeys = list(hk.failed)
        self.sampler.start()
        self.poller.start()
        log.info("Overlay připraven – %s ho zobrazí.", hotkey_label(cfg.hotkeys.toggle))

        def started() -> None:
            if cfg.window.start_visible or "toggle" in hk.failed:
                self.show()

        try:
            webview.start(started)
        finally:
            hk.stop()
            self.sampler.stop()


def _bring_to_front(title: str) -> None:  # pragma: no cover - Windows only
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        log.debug("SetForegroundWindow selhal", exc_info=True)


def acquire_single_instance() -> Any:  # pragma: no cover - Windows only
    """A handle to keep alive, or None when another overlay already runs."""
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def run(cfg: Config) -> int:  # pragma: no cover - GUI
    lock = acquire_single_instance()
    if lock is None:
        log.error("Ultimate Overlay už běží.")
        return 1
    Controller(cfg).run()
    return 0
