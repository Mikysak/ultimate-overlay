"""The overlay window (pywebview / WebView2), its JS API, the background state poller and the health watch."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .config import Config
from . import placement, screen
from .hotkeys import HotkeyThread, hotkey_label
from .screen import work_area  # noqa: F401 - re-exported

log = logging.getLogger(__name__)

TITLE = "Ultimate Overlay"
UI_FILE = Path(__file__).resolve().parent / "ui" / "index.html"
MUTEX_NAME = "Local\\UltimateOverlaySingleInstance"
OFFSCREEN = -20000  # where the panel is created: pywebview shows a transparent window while its page loads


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
                "alerts": bool(self._cfg.alerts.enabled), "banner": self._ctl.banner is not None,
                "hotkeys_failed": list(self._ctl.failed_hotkeys)}

    def snapshot(self) -> dict:
        out = self._poller.state()
        out["sensors"] = self._sampler.latest()
        out["health"] = self._ctl.health_snapshot()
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

    def alert_test(self) -> bool:
        """Show a sample notification so the user knows what an alert looks like."""
        return self._ctl.notify([{"level": "warn", "text": "Zkouška: takhle tě overlay upozorní na problém."}])

    def hide(self) -> None:
        self._ctl.hide()

    def reset_position(self) -> None:
        self._ctl.reset_position()

    def quit(self) -> None:
        self._ctl.quit()


class Controller:
    """Owns the window and decides when the background work runs."""

    def __init__(self, cfg: Config) -> None:
        from .banner import Banner
        from .health import HealthMonitor
        from .media import MediaController
        from .sensors import Sampler

        self.cfg = cfg
        a = cfg.alerts
        self.monitor = HealthMonitor(a.sustain_s, repeat_s=a.repeat_min * 60.0, on_event=_log_event) \
            if a.enabled else None
        self.banner = Banner(a.banner_s, a.sound) if a.enabled and a.banner_s > 0 else None
        self.visible = False
        self.failed_hotkeys: list[str] = []
        self.window: Any = None
        self._placed: tuple[int, int] | None = None  # where show() put the panel (to notice a drag)
        self.sampler = Sampler(cfg.sensors.interval_ms, cfg.sensors.top_processes, cfg.sensors.hwinfo,
                               cfg.sensors.history, watch_interval_s=a.interval_s if a.enabled else 0.0,
                               on_sample=self._on_sample if (a.enabled or cfg.server.enabled) else None)
        self._last_lock = threading.Lock()
        self._last_sample: dict | None = None  # newest sample of any kind (full or light), for the status server
        self.status_server: Any = None
        self.media = MediaController()
        self.poller = StatePoller(cfg, self.media, self.sampler.active)
        self.api = Api(cfg, self.sampler, self.media, self.poller, self)

    def _on_sample(self, data: dict) -> None:
        """Sampler thread: evaluate the health of every sample (full or light) and notify about new alerts."""
        from . import health, phone

        with self._last_lock:
            self._last_sample = data
        if self.monitor is None:
            return
        checks, missing = health.collect(data, self.cfg.alerts)
        events = self.monitor.update(checks, time.monotonic(), missing, partial=bool(data.get("light")))
        if events:
            self.notify(self.monitor.active() or events)
            if self.cfg.alerts.phone and self.cfg.jarvis.enabled:
                phone.notify_events(events, self.cfg.jarvis.url, self.cfg.alerts.phone_level)

    def status_document(self) -> dict:
        """The /status answer: newest sample without `history` / `top` (no process names leave the overlay)."""
        from . import status_server

        with self._last_lock:
            sample = self._last_sample
        return status_server.build_status(sample, self.health_snapshot())

    def notify(self, alerts: list[dict]) -> bool:
        return self.banner.show(alerts) if self.banner is not None else False

    def health_snapshot(self) -> dict | None:
        return self.monitor.snapshot() if self.monitor is not None else None

    def show(self) -> None:  # pragma: no cover - GUI
        self.visible = True
        self.sampler.active.set()
        self.poller.kick.set()
        self._place()
        self.window.show()
        _bring_to_front(TITLE)
        self._js("window.onShow && window.onShow()")

    def _box(self) -> tuple[int, int, int, int]:  # pragma: no cover - Windows only
        """Where the panel belongs on the screens as they are right now (resolution and monitors change)."""
        w = self.cfg.window
        area = screen.work_area()
        default = geometry(area, w.width, w.side, w.margin)
        box = placement.choose_position(placement.load_state(), default, screen.virtual_bounds(), area)
        return box

    def _place(self) -> None:  # pragma: no cover - Windows only
        """Move and resize the hidden window in one call, before it is shown (no flash at the old place)."""
        x, y, w, h = self._box()
        self._placed = (x, y)
        try:
            hwnd = screen.find_window(TITLE)
            if hwnd and screen.place_window(hwnd, x, y, w, h):
                return
        except Exception:  # noqa: BLE001
            log.exception("Umístění panelu selhalo")
        self.window.move(x, y)  # fallback: pywebview's own move (no resize)

    def _remember_position(self) -> None:  # pragma: no cover - Windows only
        """Save the position when the user has dragged the panel since it was placed."""
        try:
            rect = screen.window_rect(screen.find_window(TITLE))
            if rect and self._placed and (rect[0], rect[1]) != self._placed:
                if placement.save_state((rect[0], rect[1])):
                    self._placed = (rect[0], rect[1])
        except Exception:  # noqa: BLE001
            log.debug("Uložení polohy selhalo", exc_info=True)

    def reset_position(self) -> None:  # pragma: no cover - GUI
        """Double click on the top bar: dock to the edge again and forget the saved position."""
        placement.save_state(None)
        if self.visible:
            self._place()

    def hide(self) -> None:  # pragma: no cover - GUI
        if self.visible:
            self._remember_position()
        self.visible = False
        self.sampler.active.clear()  # nothing is sampled while hidden: zero cost during a game
        if self.window is not None:
            self.window.hide()

    def quit(self) -> None:  # pragma: no cover - GUI
        if self.visible:
            self._remember_position()
        self.sampler.active.clear()
        if self.banner is not None:
            self.banner.destroy()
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
        area = screen.work_area()
        previous = _foreground_window()  # creating the (hidden) windows takes the focus: give it back afterwards
        x, y, w, h = geometry(area, cfg.window.width, cfg.window.side, cfg.window.margin)
        self.window = webview.create_window(
            TITLE, url=UI_FILE.as_uri(), width=w, height=h, x=OFFSCREEN, y=OFFSCREEN, frameless=True, easy_drag=False,
            on_top=True, transparent=True, resizable=False, hidden=True, js_api=self.api)
        if self.banner is not None:
            self.banner.create(webview, area)
        keys = {"toggle": cfg.hotkeys.toggle, "play_pause": cfg.hotkeys.play_pause,
                "next_track": cfg.hotkeys.next_track, "prev_track": cfg.hotkeys.prev_track}
        hk = HotkeyThread(keys, self.on_hotkey)
        hk.start()
        hk.ready.wait(3.0)
        self.failed_hotkeys = list(hk.failed)
        self.sampler.start()
        self.poller.start()
        if cfg.server.enabled:
            from .status_server import StatusServer

            self.status_server = StatusServer(cfg.server.port, self.status_document)
            self.status_server.start()  # a busy port only logs a warning
        if cfg.sensors.hwinfo and cfg.sensors.hwinfo_task:
            threading.Thread(target=_start_hwinfo, args=(cfg.sensors.hwinfo_task,), name="hwinfo", daemon=True).start()
        log.info("Overlay připraven – %s ho zobrazí.", hotkey_label(cfg.hotkeys.toggle))

        def started() -> None:
            if cfg.window.start_visible or "toggle" in hk.failed:
                self.show()
                return
            # pywebview shows (and activates) a transparent window when its page starts loading, whatever
            # `hidden` says: wait for the pages, then really hide it and give the focus back.
            for w in (self.window, self.banner.window if self.banner is not None else None):
                if w is not None:
                    w.events.loaded.wait(10)
            if not self.visible:
                self.window.hide()
                _restore_foreground(previous)

        try:
            webview.start(started)
        finally:
            hk.stop()
            self.sampler.stop()
            if self.status_server is not None:
                self.status_server.stop()


def _start_hwinfo(task: str) -> None:  # pragma: no cover - external process
    from .sensors import hwinfo

    result = hwinfo.ensure_running(task)
    if result == "started":
        log.info("HWiNFO spuštěno na pozadí (úloha %s).", task)
    elif result == "no-task":
        log.info("HWiNFO neběží a úloha %s neexistuje – jednorázově spusť scripts\\setup_hwinfo.ps1.", task)
    elif result == "failed":
        log.warning("HWiNFO se nepodařilo spustit (úloha %s).", task)


def _log_event(ev: dict) -> None:
    if ev["kind"] == "cleared":
        log.info("Hardware: %s", ev["text"])
    else:
        log.warning("Hardware (%s): %s", ev["level"], ev["text"])


def _foreground_window() -> int:  # pragma: no cover - Windows only
    try:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        return 0


def _restore_foreground(hwnd: int) -> None:  # pragma: no cover - Windows only
    """Hand the focus back to the window that had it before the overlay started (e.g. a game)."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if hwnd and user32.IsWindow(hwnd) and user32.GetForegroundWindow() != hwnd:
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        log.debug("Vrácení fokusu selhalo", exc_info=True)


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
