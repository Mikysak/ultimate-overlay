"""The overlay window (pywebview / WebView2), its JS API, the background state poller and the health watch."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from . import i18n
from .closedset import ClosedSections
from .counter import CounterManager
from .config import Config
from . import placement, screen
from .layout import MIN_H, MIN_W, Layout, fit_rect, valid_mode, valid_page, valid_section
from .hotkeys import HotkeyThread, hotkey_label
from .i18n import t
from .screen import work_area  # noqa: F401 - re-exported

log = logging.getLogger(__name__)

TITLE = "Ultimate Overlay"
UI_FILE = Path(__file__).resolve().parent / "ui" / "index.html"
MUTEX_NAME = "Local\\UltimateOverlaySingleInstance"
WIDGET_QUERY = "?section="
OFFSCREEN = -20000  # where the panel is created: pywebview shows a transparent window while its page loads


def geometry(area: tuple[int, int, int, int], width: int, side: str, margin: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of a full-height panel docked to one side of `area`."""
    left, top, right, bottom = area
    w = max(320, min(int(width), right - left - 2 * margin))
    h = max(300, bottom - top - 2 * margin)
    x = left + margin if side == "left" else right - margin - w
    return x, top + margin, w, h


def _round_on_show(window: Any, title: str) -> None:  # pragma: no cover - GUI
    """Rounded corners from Windows 11 once the native window exists (no white corners under the page's radius)."""
    def apply(*_a: Any) -> None:
        try:
            hwnd = screen.find_window(title)
            screen.round_window(hwnd)
            screen.hide_from_taskbar(hwnd)  # also on the very first (loading) show
        except Exception:  # noqa: BLE001
            log.debug("Rounding the corners of window %s failed", title, exc_info=True)
    try:
        window.events.shown += apply
    except Exception:  # noqa: BLE001
        pass


def banner_alerts(alerts: list[dict], temps_only: bool) -> list[dict]:
    """Alerts worth the on-screen banner: with `temps_only` only temperatures (not RAM / VRAM fill or power draw)."""
    from .phone import is_temperature
    return [a for a in alerts if not temps_only or is_temperature(a.get("key", ""))]


def jarvis_status(url: str, opener=None, timeout: float = 0.6) -> dict:
    """State of the local voice agent ({'running': False} when it does not answer). Loopback only."""
    if not url.startswith(("http://127.0.0.1", "http://localhost")):
        return {"running": False}
    try:
        with (opener or urllib.request.urlopen)(url.rstrip("/") + "/api/status", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        muted = data.get("mic_muted")
        return {"running": True, "mode": data.get("mode"), "llm_ok": bool(data.get("llm_ok")),
                "vision": bool(data.get("vision_loaded")), "switching": bool(data.get("switching")),
                "muted": muted if isinstance(muted, bool) else None}  # None = an older Jarvis that does not report it
    except Exception:  # noqa: BLE001 - not running / old version
        return {"running": False}


class StatePoller(threading.Thread):
    """Media, volume and Jarvis state, refreshed only while the overlay is visible."""

    def __init__(self, cfg: Config, media: Any, active: threading.Event) -> None:
        super().__init__(name="state", daemon=True)
        self.cfg, self.media, self.active = cfg, media, active
        self.kick = threading.Event()
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"media": None, "volume": None, "jarvis": None}
        self._slow_at = 0.0

    def run(self) -> None:  # pragma: no cover - thread
        from .media import get_volume

        while True:
            self.active.wait()
            try:
                new: dict[str, Any] = {"media": self.media.snapshot(), "volume": get_volume()}
                now = time.monotonic()
                if now >= self._slow_at:  # things that change rarely
                    self._slow_at = now + 5.0
                    if self.cfg.jarvis.enabled:
                        new["jarvis"] = jarvis_status(self.cfg.jarvis.url)
                with self._lock:
                    self._state.update(new)
            except Exception:  # noqa: BLE001
                log.exception("Reading the state failed")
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
        self._snap_lock = threading.Lock()
        self._snap_box: dict[str, tuple[float, dict]] = {"v": (0.0, {})}  # shared by the per-widget copies
        self._section: str | None = None

    def for_section(self, section: str) -> "Api":
        """A copy for one widget window: same state (lock, snapshot cache, controller), knows its own section."""
        import copy

        twin = copy.copy(self)
        twin._section = section
        return twin

    def my_section(self) -> str | None:
        """The section of the window that asks (None = the combined panel)."""
        return self._section

    def init(self, section: Any = None) -> dict:
        """Static facts for a page. `section` = the `?section=` of a widget window (None = the combined panel);
        an unknown one is refused."""
        if section is not None and valid_page(section) is None:
            return {"error": "unknown section"}
        return {"section": section, "layout": self._ctl.layout.info(), "counter": self._ctl.counter_info(),
                "hotkey": hotkey_label(self._cfg.hotkeys.toggle),
                "interval_ms": self._cfg.sensors.interval_ms,
                "jarvis": bool(self._cfg.jarvis.enabled), "jarvis_app": bool(self._cfg.jarvis.app_dir.strip()),
                "alerts": bool(self._cfg.alerts.enabled), "banner": self._ctl.banner is not None,
                "hotkeys_failed": list(self._ctl.failed_hotkeys), **self.i18n()}

    def i18n(self) -> dict:
        """Active language, its dictionary and the choices of the language switch."""
        names = i18n.LANG_NAMES
        return {"lang": i18n.language(), "strings": i18n.dictionary(),
                "language_setting": self._ctl.language_setting(),
                "languages": [{"code": c, "name": names.get(c, c)} for c in i18n.available()]}

    def i18n_fallback(self) -> dict:
        """English texts, asked for by the page only when a key is missing in the active language."""
        return i18n.fallback()

    def js_error(self, message: Any) -> bool:
        """A JavaScript error of the page (message only, no URL / data), so a broken render shows up in the log."""
        text = "".join(c if c.isprintable() else " " for c in str(message))[:300]
        log.warning("UI script error [%s]: %s", self._section or "panel", text)
        return True

    def set_language(self, lang: Any) -> dict:
        """The language select: saved in data/layout.json, applied to every open window without a restart."""
        ok = isinstance(lang, str) and self._ctl.set_language(lang)
        return {"ok": ok, **self.i18n()}

    def snapshot(self) -> dict:
        """The same prepared data for every window: widgets asking within 300 ms share one snapshot."""
        with self._snap_lock:
            at, cached = self._snap_box["v"]
            if cached and time.monotonic() - at < 0.3:
                return cached
            out = self._poller.state()
            out["sensors"] = self._sampler.latest()
            out["health"] = self._ctl.health_snapshot()
            out["time"] = time.strftime("%H:%M")
            out["date"] = time.strftime(t("date.format"))
            self._snap_box["v"] = (time.monotonic(), out)
            return out

    def layout_info(self) -> dict:
        return self._ctl.layout.info()

    def counter(self) -> dict:
        """The mini counter window polls this: texts ready to show, prepared once a second by the counter loop."""
        return self._ctl.counter_payload()

    def counter_info(self) -> dict:
        return self._ctl.counter_info()

    def counter_set(self, enabled: Any = None, corner: Any = None, items: Any = None, show_tech: Any = None) -> dict:
        """The counter card in Settings: show / hide, corner, items (saved in data/layout.json)."""
        ok = self._ctl.counter_apply(enabled, corner, items, show_tech)
        return {"ok": ok, "counter": self._ctl.counter_info()}

    def counter_lock(self, locked: Any) -> dict:
        """The lock control on the counter strip: locked = it stays where it is, unlocked = drag the strip."""
        ok = self._ctl.counter.set_locked(locked) if isinstance(locked, bool) else False
        return {"ok": ok, "locked": locked if ok else None}

    def counter_reset(self) -> dict:
        """Settings -> "Reset position": back to the chosen corner of the game's monitor."""
        return {"ok": self._ctl.counter.reset_position(), "counter": self._ctl.counter_info()}

    def layout_mode(self, mode: Any) -> dict:
        """Switch between the combined panel and the section widgets (saved)."""
        ok = valid_mode(mode) is not None and self._ctl.switch_mode(str(mode))
        return {"ok": ok, **self._ctl.layout.info()}

    def section_lock(self, section: Any, locked: Any) -> dict:
        ok = self._ctl.lock_section(section, locked)
        return {"ok": ok, "locked": bool(locked) if ok else None}

    def section_enable(self, section: Any, enabled: Any) -> dict:
        ok = self._ctl.enable_section(section, enabled)
        return {"ok": ok, **self._ctl.layout.info()}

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

    def jarvis_command(self, kind: str, value: Any = None) -> dict:
        """Mode / mute / stop for the local voice agent (one WebSocket message from here, not from the page)."""
        from . import jarvis

        if not self._cfg.jarvis.enabled:
            return {"ok": False, "message": t("jarvis.disabled")}
        out = jarvis.send_command(self._cfg.jarvis.url, kind, value)
        self._poller.kick.set()
        return out

    def jarvis_power(self) -> dict:
        """The one on/off button: Jarvis in "off" -> "full", any other mode -> "off". Asks the agent for its
        current mode first (the polled state can be seconds old)."""
        from . import jarvis

        if not self._cfg.jarvis.enabled:
            return {"ok": False, "message": t("jarvis.disabled")}
        st = jarvis_status(self._cfg.jarvis.url)
        target = jarvis.power_target(st)
        if target is None:
            return {"ok": False, "message": t("jarvis.not_running") if not st.get("running") else t("jarvis.switching")}
        out = jarvis.send_command(self._cfg.jarvis.url, "mode", target)
        self._poller.kick.set()
        return out

    def fit(self, height: Any) -> dict:
        """The page reports the real height of its content (physical pixels); the window of the caller (a section
        widget, or the combined panel) is resized to it. The width and the place stay."""
        if isinstance(height, bool) or not isinstance(height, (int, float)):
            return {"ok": False}
        return {"ok": self._ctl.fit_window(self._section, height)}

    def jarvis_open(self) -> dict:
        from . import jarvis

        return jarvis.launch_app(self._cfg.jarvis.app_dir)

    def alert_test(self) -> bool:
        """Show a sample notification so the user knows what an alert looks like."""
        return self._ctl.notify([{"level": "warn", "text": t("alert.test")}])

    def hide(self) -> None:
        self._ctl.hide()

    def close_section(self) -> None:
        """The X of a section widget: closes only this widget (the whole overlay in the single-panel mode)."""
        if self._section:
            self._ctl.close_section(self._section)
        else:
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
        self.layout = Layout(mode=cfg.layout.mode).load()
        i18n.load(self.language_setting())
        self.widgets: dict[str, Any] = {}  # section id -> its window (created when first needed, then only hidden)
        self._wplaced: dict[str, tuple[int, int, int, int]] = {}  # where show() put each widget
        self._shown_mode: str | None = None  # the mode the visible windows were opened in
        self._mode_lock = threading.RLock()
        self._closed = ClosedSections()  # widgets closed with their own X during this showing
        self._game = False  # a fullscreen game is in the foreground: windows are click-through
        self._ct_lock = threading.Lock()
        self._ct_saved: dict[int, int] = {}  # hwnd -> extended style before click-through
        self._placed: tuple[int, int] | None = None  # where show() put the panel (to notice a drag)
        self.sampler = Sampler(cfg.sensors.interval_ms, cfg.sensors.top_processes, cfg.sensors.hwinfo,
                               cfg.sensors.history, watch_interval_s=a.interval_s if a.enabled else 0.0,
                               on_sample=self._on_sample)
        self._last_lock = threading.Lock()
        self._last_sample: dict | None = None  # newest sample of any kind (full or light), for the status server and the counter
        self.counter = CounterManager(cfg, self.layout, self._newest_sample, self.sampler)
        self.counter.set_overlay_visible(False)  # the overlay starts hidden; the counter shows with it
        self.status_server: Any = None
        self.media = MediaController()
        self.poller = StatePoller(cfg, self.media, self.sampler.active)
        self.api = Api(cfg, self.sampler, self.media, self.poller, self)

    def _newest_sample(self) -> dict | None:
        with self._last_lock:
            return self._last_sample

    def counter_info(self) -> dict:
        return self.counter.info()

    def counter_payload(self) -> dict:
        return self.counter.current()

    def counter_apply(self, enabled: Any, corner: Any, items: Any, show_tech: Any = None) -> bool:  # pragma: no cover - GUI
        if enabled is True:
            self._ensure_counter_window()
        return self.counter.apply_settings(enabled, corner, items, show_tech)

    def toggle_counter(self) -> None:  # pragma: no cover - GUI
        """The counter hotkey: switches the counter on / off, independent of the overlay (works while it is hidden)."""
        if not self.counter.visible():
            self._ensure_counter_window()
        self.counter.toggle()

    def _ensure_counter_window(self) -> None:  # pragma: no cover - GUI
        """Create the counter window the first time it is needed (a hidden WebView2 window costs memory)."""
        if self.counter.window is not None:
            return
        import webview

        previous = _foreground_window()
        win = self.counter.create(webview, self.api, _round_on_show)
        self._settle([win], previous)
        self.counter.start()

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
                phone.notify_events(events, self.cfg.jarvis.url, self.cfg.alerts.phone_level,
                                    temps_only=self.cfg.alerts.phone_temps_only)

    def language_setting(self) -> str:
        """The configured value: the choice made in the overlay, else [ui] language."""
        return self.layout.language or self.cfg.ui.language

    def set_language(self, lang: str) -> bool:
        """Save the choice and re-render every window (the banner is rendered per alert, in the active language)."""
        if not self.layout.set_language(lang):
            return False
        self.layout.save()
        i18n.load(lang)

        def refresh() -> None:  # own thread: this runs inside a js_api call of one of these very windows
            for win in (self.window, *self.widgets.values()):
                if win is not None:
                    self._js("window.applyLang && window.applyLang()", win)

        threading.Thread(target=refresh, name="lang", daemon=True).start()
        return True

    def status_document(self) -> dict:
        """The /status answer: newest sample without `history` / `top` (no process names leave the overlay)."""
        from . import status_server

        with self._last_lock:
            sample = self._last_sample
        return status_server.build_status(sample, self.health_snapshot())

    def notify(self, alerts: list[dict]) -> bool:
        alerts = banner_alerts(alerts, self.cfg.alerts.banner_temps_only)
        if not alerts:  # e.g. only RAM / VRAM fill: no pop-up (the health card still lists it)
            return False
        return self.banner.show(alerts) if self.banner is not None else False

    def health_snapshot(self) -> dict | None:
        return self.monitor.snapshot() if self.monitor is not None else None

    def show(self) -> None:  # pragma: no cover - GUI
        with self._mode_lock:
            self.visible = True
            self.counter.set_overlay_visible(True)  # the main hotkey shows the counter too (if it is enabled)
            self._closed.clear()  # a new showing brings every enabled widget back
            self._detect_game()
            self._shown_mode = self.layout.mode
            if self._shown_mode == "sections" and not self.layout.enabled_ids():
                # every section switched off: the hotkey would show nothing at all – show the combined panel instead
                log.info("No section is enabled – showing the merged panel.")
                self._shown_mode = "panel"
            self.sampler.active.set()
            self.poller.kick.set()
            if self._shown_mode == "sections":
                self._show_widgets()
                return
            self._place()
            self.window.show()
            _bring_to_front(TITLE)
            self._js("window.onShow && window.onShow()")
            self._sync_click_through()

    def _box(self) -> tuple[int, int, int, int]:  # pragma: no cover - Windows only
        """Where the panel belongs on the screens as they are right now (resolution and monitors change)."""
        w = self.cfg.window
        area = screen.work_area()
        default = geometry(area, w.width, w.side, w.margin)
        x, y, bw, bh = placement.choose_position(placement.load_state(), default, screen.virtual_bounds(), area)
        if self.layout.panel_h:  # the height the content needed last time (see fit_window)
            bh = min(bh, self.layout.panel_h)
        return x, y, bw, bh

    def fit_window(self, section: str | None, height: float) -> bool:  # pragma: no cover - Windows only
        """Resize the panel (`section` None) or one widget to the content height the page measured. Persisted."""
        if not self.visible:
            return False
        try:
            sid = None
            if section is None:
                if self._shown_mode == "sections":
                    return False
                title = TITLE
            else:
                sid = valid_section(section)
                if sid is None or self._shown_mode != "sections":
                    return False
                title = self.widget_title(sid)
            hwnd = screen.find_window(title)
            rect = screen.window_rect(hwnd) if hwnd else None
            if rect is None:
                return False
            old = (rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
            new = fit_rect(old, height, screen.monitor_work_areas() or [screen.work_area()])
            if new is None:
                return False
            if new != old and not screen.place_window(hwnd, *new):
                return False
            if sid is None:
                changed = self.layout.set_panel_height(new[3])
            else:
                changed = self.layout.set_height(sid, new[3])
                if self._wplaced.get(sid) == old:
                    self._wplaced[sid] = new  # not a user drag: keep _remember_widgets from taking it for one
            if changed:
                self.layout.save()
            return True
        except Exception:  # noqa: BLE001
            log.debug("Fitting the window size failed", exc_info=True)
            return False

    def _place(self) -> None:  # pragma: no cover - Windows only
        """Move and resize the hidden window in one call, before it is shown (no flash at the old place)."""
        x, y, w, h = self._box()
        self._placed = (x, y)
        try:
            hwnd = screen.find_window(TITLE)
            screen.hide_from_taskbar(hwnd)  # before the show: the overlay lives in the background, not on the taskbar
            if hwnd and screen.place_window(hwnd, x, y, w, h):
                return
        except Exception:  # noqa: BLE001
            log.exception("Placing the panel failed")
        self.window.move(x, y)  # fallback: pywebview's own move (no resize)

    def _remember_position(self) -> None:  # pragma: no cover - Windows only
        """Save the position when the user has dragged the panel since it was placed."""
        try:
            rect = screen.window_rect(screen.find_window(TITLE))
            if rect and self._placed and (rect[0], rect[1]) != self._placed:
                if placement.save_state((rect[0], rect[1])):
                    self._placed = (rect[0], rect[1])
        except Exception:  # noqa: BLE001
            log.debug("Saving the position failed", exc_info=True)

    def reset_position(self) -> None:  # pragma: no cover - GUI
        """Double click on the top bar: dock to the edge again and forget the saved position."""
        placement.save_state(None)
        if self.visible:
            self._place()

    # --- section widgets
    @staticmethod
    def widget_title(section: str) -> str:
        return f"{TITLE} [{section}]"

    def _create_widgets(self, webview: Any) -> list[Any]:  # pragma: no cover - GUI
        """Windows for the enabled sections that have none yet (hidden off-screen, like the panel)."""
        created = []
        for sid in self.layout.enabled_ids():
            if sid in self.widgets:
                continue
            w, h = self.layout.size(sid)
            win = webview.create_window(
                # the page asks its API for the section (my_section): a "?section=" in a file:// URL made WebView2
                # look for a file of that name ("Soubor nebyl nalezen", 4. 12. 2026)
                self.widget_title(sid), url=UI_FILE.as_uri(), width=w, height=h,
                x=OFFSCREEN, y=OFFSCREEN, frameless=True, easy_drag=False, on_top=True, transparent=True,
                resizable=False, hidden=True, min_size=(MIN_W, MIN_H), js_api=self.api.for_section(sid))
            _round_on_show(win, self.widget_title(sid))
            self.widgets[sid] = win
            created.append(win)
        return created

    @staticmethod
    def _settle(windows: list[Any], previous: int) -> None:  # pragma: no cover - GUI
        """pywebview shows a transparent window while its page loads: wait, hide it, give the focus back."""
        for w in windows:
            w.events.loaded.wait(10)
        for w in windows:
            w.hide()
        _restore_foreground(previous)

    def _show_widgets(self) -> None:  # pragma: no cover - GUI
        import webview

        previous = _foreground_window()
        fresh = self._create_widgets(webview)
        if fresh:
            self._settle(fresh, previous)
        plan = self.layout.plan(screen.monitor_work_areas(), screen.work_area(), self.cfg.window.margin)
        if self._closed:  # closed with their own X for this showing: stay hidden
            keep = set(self._closed.to_show(plan))
            plan = {sid: r for sid, r in plan.items() if sid in keep}
            if not plan and self.visible:
                self.hide()
                return
        for sid, win in self.widgets.items():
            if sid not in plan:
                win.hide()
        for sid, (x, y, w, h) in plan.items():
            win = self.widgets[sid]
            self._wplaced[sid] = (x, y, w, h)
            try:
                hwnd = screen.find_window(self.widget_title(sid))
                screen.hide_from_taskbar(hwnd)  # no taskbar button per section (user's decision 4. 12. 2026)
                if not (hwnd and screen.place_window(hwnd, x, y, w, h)):
                    win.move(x, y)
            except Exception:  # noqa: BLE001
                log.exception("Placing section %s failed", sid)
            win.show()
            self._js("window.setLocked && window.setLocked(%s);window.onShow && window.onShow()"
                     % ("true" if self.layout.is_locked(sid) else "false"), win)
        self._sync_click_through()

    def close_section(self, section: Any) -> bool:  # pragma: no cover - GUI
        """X of one widget: hide just it until the next showing; the last one closed hides the whole overlay."""
        sid = valid_section(section)
        with self._mode_lock:
            if sid is None or not self.visible or self._shown_mode != "sections":
                self.hide()
                return False
            self._remember_widgets()
            self._closed.add(sid)
            win = self.widgets.get(sid)
            if win is not None:
                win.hide()
                self._js("window.onHide && window.onHide()", win)
            if self._closed.all_closed(self.layout.enabled_ids()):
                self.hide()
            return True

    # --- click-through while a game is in the foreground
    def _window_titles(self) -> list[str]:
        return [TITLE, *(self.widget_title(sid) for sid in self.widgets)]  # not the banner: it is click-through already

    def _sync_click_through(self) -> None:  # pragma: no cover - Windows only
        """Bring every overlay window to the current state (idempotent; also for widgets created later)."""
        if not self.cfg.window.click_through_in_game:
            return
        with self._ct_lock:
            for title in self._window_titles():
                try:
                    hwnd = screen.find_window(title)
                    if hwnd:
                        screen.set_click_through(hwnd, self._game, self._ct_saved)
                except Exception:  # noqa: BLE001
                    log.debug("Click-through for %s failed", title, exc_info=True)

    def _detect_game(self) -> bool:  # pragma: no cover - Windows only
        """Update `_game` from the foreground window; True when it changed. The overlay's own window in the
        foreground says nothing (keeps the state)."""
        if not self.cfg.window.click_through_in_game:
            return False
        import os

        try:
            rect, mon, cls, pid = screen.foreground_info()
        except Exception:  # noqa: BLE001
            log.debug("Detecting the foreground window failed", exc_info=True)
            return False
        if pid == os.getpid():
            return False
        game = screen.is_game_window(rect, mon, cls, pid, os.getpid())
        if game == self._game:
            return False
        self._game = game
        log.info("Game in the foreground – overlay is click-through" if game else "Game no longer in the foreground – overlay is clickable again")
        return True

    def _game_watch(self) -> None:  # pragma: no cover - thread
        while True:
            time.sleep(1.0)
            try:
                if self.visible and self._detect_game():
                    self._sync_click_through()
            except Exception:  # noqa: BLE001
                log.debug("Game watching failed", exc_info=True)

    def _remember_widgets(self) -> None:  # pragma: no cover - Windows only
        """Save where the user dragged the (unlocked) widgets since they were placed."""
        changed = False
        for sid in list(self._wplaced):
            if self.layout.is_locked(sid):
                continue
            try:
                rect = screen.window_rect(screen.find_window(self.widget_title(sid)))
                if rect is None:
                    continue
                now = (rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
                if now != self._wplaced[sid] and self.layout.set_rect(sid, *now):
                    self._wplaced[sid] = now
                    changed = True
            except Exception:  # noqa: BLE001
                log.debug("Saving the position of section %s failed", sid, exc_info=True)
        if changed:
            self.layout.save()

    def _hide_widgets(self) -> None:  # pragma: no cover - GUI
        self._remember_widgets()
        for win in self.widgets.values():
            win.hide()
            self._js("window.onHide && window.onHide()", win)

    def switch_mode(self, mode: str) -> bool:  # pragma: no cover - GUI
        """Panel <-> sections at runtime; saved. Reopens the windows when the overlay is visible."""
        with self._mode_lock:
            if not self.layout.set_mode(mode):
                return False
            was = self.visible
            if was:
                self.hide()
            self.layout.save()
            if was:
                self.show()
            return True

    def lock_section(self, section: Any, locked: Any) -> bool:  # pragma: no cover - GUI
        sid = valid_section(section)
        if sid is None or not isinstance(locked, bool):
            return False
        with self._mode_lock:
            if locked:
                self._remember_widgets()  # lock where it stands now
            ok = self.layout.set_locked(sid, locked)
            if ok:
                self.layout.save()
                win = self.widgets.get(sid)
                if win is not None:
                    self._js("window.setLocked && window.setLocked(%s)" % ("true" if locked else "false"), win)
            return ok

    def enable_section(self, section: Any, enabled: Any) -> bool:  # pragma: no cover - GUI
        sid = valid_section(section)
        if sid is None or not isinstance(enabled, bool):
            return False
        with self._mode_lock:
            if not self.layout.set_enabled(sid, enabled):
                return False
            if self.visible and self._shown_mode == "sections":
                self._remember_widgets()
                if not self.layout.enabled_ids():
                    self.layout.save()
                    self.hide()
                    return True
                self._show_widgets()
            self.layout.save()
            return True

    def hide(self) -> None:  # pragma: no cover - GUI
        with self._mode_lock:
            was_visible, mode = self.visible, self._shown_mode or self.layout.mode
            self.visible = False
            self.counter.set_overlay_visible(False)  # ... and hides it with everything else
            self.sampler.active.clear()  # nothing is sampled while hidden: zero cost during a game
            if mode == "sections":
                if was_visible:
                    self._hide_widgets()
                return
            if was_visible:
                self._remember_position()
            if self.window is not None:
                self.window.hide()
                self._js("window.onHide && window.onHide()")

    def quit(self) -> None:  # pragma: no cover - GUI
        with self._mode_lock:
            if self.visible:
                if self._shown_mode == "sections":
                    self._remember_widgets()
                else:
                    self._remember_position()
            self.sampler.active.clear()
            if self.banner is not None:
                self.banner.destroy()
            self.counter.destroy()
            for win in self.widgets.values():
                try:
                    win.destroy()
                except Exception:  # noqa: BLE001
                    log.debug("Could not close the section window", exc_info=True)
            if self.window is not None:
                self.window.destroy()  # ends webview.start(); run() then stops the hotkey thread

    def _js(self, code: str, window: Any = None) -> None:  # pragma: no cover
        try:
            (window or self.window).evaluate_js(code)
        except Exception:  # noqa: BLE001
            log.debug("evaluate_js selhal", exc_info=True)

    def on_hotkey(self, name: str) -> None:  # pragma: no cover - GUI
        if name == "toggle":
            self.hide() if self.visible else self.show()
        elif name == "counter":
            self.toggle_counter()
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
        _round_on_show(self.window, TITLE)
        if self.banner is not None:
            self.banner.create(webview, area)
        if self.layout.mode == "sections":
            self._create_widgets(webview)  # created now so the first show is instant
        counter_on = bool(self.counter.settings()["enabled"])
        if counter_on:
            self.counter.create(webview, self.api, _round_on_show)
        keys = {"counter": cfg.counter.hotkey, "toggle": cfg.hotkeys.toggle, "play_pause": cfg.hotkeys.play_pause,
                "next_track": cfg.hotkeys.next_track, "prev_track": cfg.hotkeys.prev_track}
        hk = HotkeyThread(keys, self.on_hotkey)
        hk.start()
        hk.ready.wait(3.0)
        self.failed_hotkeys = list(hk.failed)
        self.sampler.start()
        self.poller.start()
        if cfg.window.click_through_in_game:
            threading.Thread(target=self._game_watch, name="game-watch", daemon=True).start()
        if cfg.server.enabled:
            from .status_server import StatusServer

            # POST /show: Jarvis's "open gaming overlay" shows it (never hides it, unlike the toggle hotkey)
            self.status_server = StatusServer(cfg.server.port, self.status_document,
                                              on_show=lambda: None if self.visible else self.show())
            self.status_server.start()  # a busy port only logs a warning
        if cfg.sensors.hwinfo and cfg.sensors.hwinfo_task:
            threading.Thread(target=_start_hwinfo, args=(cfg.sensors.hwinfo_task,), name="hwinfo", daemon=True).start()
        log.info("Overlay ready – %s shows it.", hotkey_label(cfg.hotkeys.toggle))

        def start_counter() -> None:
            """The counter window was created at startup ([counter] enabled / saved choice): settle it, then run."""
            win = self.counter.window
            if win is None:
                return
            win.events.loaded.wait(10)
            win.hide()  # pywebview showed (and activated) it while its page loaded
            _restore_foreground(previous)
            self.counter.start()
            self.counter.set_enabled(True, save=False, reveal=False)
            self.counter.set_overlay_visible(self.visible)  # waits for the first showing unless the overlay is up

        def started() -> None:
            if cfg.window.start_visible or "toggle" in hk.failed:
                self.show()
                start_counter()
                return
            # pywebview shows (and activates) a transparent window when its page starts loading, whatever
            # `hidden` says: wait for the pages, then really hide it and give the focus back.
            for w in (self.window, self.banner.window if self.banner is not None else None, *self.widgets.values()):
                if w is not None:
                    w.events.loaded.wait(10)
            if not self.visible:
                self.window.hide()
                for w in self.widgets.values():
                    w.hide()
                _restore_foreground(previous)
            start_counter()

        try:
            webview.start(started)
        finally:
            hk.stop()
            self.counter.shutdown()
            self.sampler.stop()
            if self.status_server is not None:
                self.status_server.stop()


def _start_hwinfo(task: str) -> None:  # pragma: no cover - external process
    from .sensors import hwinfo

    result = hwinfo.ensure_running(task)
    if result == "started":
        log.info("HWiNFO started in the background (task %s).", task)
    elif result == "no-task":
        log.info("HWiNFO is not running and task %s does not exist – run scripts\\setup_hwinfo.ps1 once.", task)
    elif result == "failed":
        log.warning("Could not start HWiNFO (task %s).", task)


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
        log.debug("Restoring focus failed", exc_info=True)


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
        log.error("Ultimate Overlay is already running.")
        return 1
    Controller(cfg).run()
    return 0
