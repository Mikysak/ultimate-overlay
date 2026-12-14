"""The always-visible in-game mini counter: a small topmost strip (FPS, temperatures, GPU load, clock) that never
takes the focus and always lets the mouse through. Pure logic first (settings, texts, geometry), then `CounterManager`
which owns the window, the 1 s loop and the FPS source."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import ROOT, CounterConfig
from .fps import LS_EXE, TECH_LABELS, FpsMonitor, FpsState, choose_target
from .i18n import t

log = logging.getLogger(__name__)

ITEMS = ("fps", "fps_low", "cpu_temp", "gpu_temp", "gpu_load", "clock")  # also the order on the strip
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
SENSOR_PERIOD_S = 2.0  # the health watch samples at least this often while the counter is visible
LOOP_S = 1.0
HEIGHT = 48  # logical pixels: card with a label line over a value line (5 px padding + 1 px border each side)
CHAR_PX, LABEL_PX, PAD_PX = 10, 7, 23  # mono 16 px value char, 9 px spaced caps label char, padding + divider per item
MARGIN = 12


def valid_corner(value: object) -> str | None:
    return value if isinstance(value, str) and value in CORNERS else None


def valid_items(value: object) -> list[str] | None:
    """The known items in strip order, without duplicates; None when `value` is not a list of known ids."""
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) and v in ITEMS for v in value):
        return None
    return [i for i in ITEMS if i in value]


def effective(cfg: CounterConfig, saved: dict) -> dict:
    """The counter choices in force: what was chosen in the overlay (data/layout.json) over `[counter]`."""
    return {"enabled": saved.get("enabled", cfg.enabled), "corner": saved.get("corner", cfg.corner),
            "items": list(saved.get("items", cfg.items)), "opacity": float(cfg.opacity),
            "show_tech": saved.get("show_tech", cfg.show_tech)}


def main_gpu(sample: dict | None) -> dict | None:
    """The GPU the counter shows: the one with the most memory (light samples have no memory size: the first)."""
    gpus = [g for g in (sample or {}).get("gpus") or [] if isinstance(g, dict)]
    return max(gpus, key=lambda g: g.get("mem_total_mb") or 0, default=None)


def _deg(value: object) -> str:
    return f"{value:.0f}°C" if isinstance(value, (int, float)) and not isinstance(value, bool) else "–"


def tech_tag(techs: tuple[str, ...]) -> str:
    """`DLSS FG + LSFG` for the layers seen (innermost first); `FG` when only the fact is known."""
    return " + ".join(TECH_LABELS.get(k, "FG") for k in techs) or "FG"


def fps_item(state: FpsState, show_tech: bool = True) -> dict:
    """The FPS item: `FPS 142 · real 71` with frame generation, `FPS 142` without, or why there is no number. The
    technology tag goes after the label (`FPS · DLSS FG + LSFG`) unless the user turned it off."""
    if state.status == "permission":
        return {"id": "fps", "label": "", "value": t("counter.fps.permission"), "warn": True}
    if state.status == "missing":
        return {"id": "fps", "label": "", "value": t("counter.fps.missing"), "warn": True}
    r = state.reading
    if state.status != "ok" or r.displayed is None:
        return {"id": "fps", "label": t("counter.fps"), "value": "–"}
    value = f"{r.displayed:.0f}"
    label = t("counter.fps")
    if r.generated and r.real is not None:
        value += " · " + t("counter.real") + f" {r.real:.0f}"
        if show_tech:
            label += " · " + tech_tag(r.techs)
    return {"id": "fps", "label": label, "value": value}


def build_items(items: list[str], fps: FpsState, sample: dict | None, clock: str, show_tech: bool = True) -> list[dict]:
    """What the strip shows, in order: [{id, label, value, warn?}] (texts already in the active language)."""
    sample = sample or {}
    gpu = main_gpu(sample)
    out: list[dict] = []
    for item in items:
        if item == "fps":
            out.append(fps_item(fps, show_tech))
        elif item == "fps_low":
            low = fps.reading.low1 if fps.status == "ok" else None
            out.append({"id": item, "label": t("counter.low"), "value": f"{low:.0f}" if low is not None else "–"})
        elif item == "cpu_temp":
            out.append({"id": item, "label": t("counter.cpu"), "value": _deg((sample.get("cpu") or {}).get("temp_c"))})
        elif item == "gpu_temp":
            out.append({"id": item, "label": t("counter.gpu"), "value": _deg((gpu or {}).get("temp_c"))})
        elif item == "gpu_load":
            load = (gpu or {}).get("percent")
            out.append({"id": item, "label": t("counter.gpu_load"),
                        "value": f"{load:.0f}%" if isinstance(load, (int, float)) else "–"})
        elif item == "clock":
            out.append({"id": item, "label": "", "value": clock})
    return out


def strip_size(rows: list[dict]) -> tuple[int, int]:
    """Window size in logical pixels for the rendered items (the page uses the same monospace metrics)."""
    width = sum(max(len(r.get("label", "")) * LABEL_PX, len(r.get("value", "")) * CHAR_PX) + PAD_PX for r in rows)
    return max(72, width + 20), HEIGHT


def counter_position(corner: str, area: tuple[int, int, int, int], w: int, h: int, margin: int) -> tuple[int, int]:
    """Top-left of a w x h window in `corner` of `area` (left, top, right, bottom)."""
    left, top, right, bottom = area
    x = left + margin if corner.endswith("left") else right - margin - w
    y = top + margin if corner.startswith("top") else bottom - margin - h
    return x, y


def payload(settings: dict, fps: FpsState, sample: dict | None, clock: str) -> dict:
    """What `Api.counter()` hands to the page."""
    return {"items": build_items(settings["items"], fps, sample, clock, settings.get("show_tech", True)),
            "opacity": settings["opacity"]}


class LosslessProbe:
    """Is Lossless Scaling scaling the game's monitor right now? A visible window of `LosslessScaling.exe` that covers
    the monitor (its output window); its settings window does not count. Answered at most every `period` s."""

    def __init__(self, period: float = 3.0, clock: Callable[[], float] = time.monotonic,
                 windows: Callable[[Any], set[int]] | None = None,
                 name_of: Callable[[int], str] | None = None) -> None:
        self.period, self._clock = period, clock
        self._windows, self._name_of = windows, name_of
        self._at = -1e9
        self._mon: Any = None
        self._last = False

    def _names(self, pid: int) -> str:
        if self._name_of is not None:
            return self._name_of(pid)
        import psutil

        try:
            return psutil.Process(pid).name()
        except Exception:  # noqa: BLE001 - gone / access denied
            return ""

    def active(self, monitor: Any) -> bool:
        now = self._clock()
        if monitor == self._mon and now - self._at < self.period:
            return self._last
        self._at, self._mon = now, monitor
        try:
            if self._windows is None:
                from . import screen

                self._windows = screen.covering_window_pids
            pids = self._windows(monitor)
            self._last = any(self._names(p).lower() == LS_EXE.lower() for p in pids)
        except Exception:  # noqa: BLE001
            log.debug("Lossless Scaling probe failed", exc_info=True)
            self._last = False
        return self._last

    def is_lossless(self, pid: int) -> bool:
        return self._names(pid).lower() == LS_EXE.lower()


class CounterManager:
    """Owns the counter window, the FPS source and the 1 s loop. The loop sleeps (no work at all) while the counter is
    off. Window work happens on the loop thread / the hotkey thread through Win32 calls only, never on the UI thread."""

    TITLE = "Ultimate Overlay [counter]"

    def __init__(self, cfg: Any, layout: Any, sample_getter: Callable[[], dict | None], sampler: Any,
                 monitor: FpsMonitor | None = None) -> None:
        self.cfg, self.layout, self._sample, self._sampler = cfg, layout, sample_getter, sampler
        self.fps = monitor or FpsMonitor(self._exe_path())
        self.window: Any = None
        self._probe = LosslessProbe()
        self._game_names: dict[int, str] = {}
        self._on = False
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._payload: dict = {"items": [], "opacity": cfg.counter.opacity}
        self._base_watch = float(getattr(sampler, "watch_interval", 0.0))
        self._ct_saved: dict[int, int] = {}
        self._placed: tuple[int, int, int, int] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _exe_path(self) -> Path:
        p = Path(self.cfg.counter.presentmon_path)
        return p if p.is_absolute() else ROOT / p

    # --- settings
    def settings(self) -> dict:
        return effective(self.cfg.counter, self.layout.counter)

    def info(self) -> dict:
        """What the settings card shows."""
        return {**self.settings(), "items_all": list(ITEMS), "corners": list(CORNERS),
                "hotkey": self.cfg.counter.hotkey}

    def current(self) -> dict:
        with self._lock:
            return self._payload

    # --- window (GUI)
    def create(self, webview: Any, api: Any, round_hook: Callable[[Any, str], None]) -> Any:  # pragma: no cover - GUI
        """The (hidden, off-screen) window; like the section widgets, pywebview shows it while its page loads."""
        if self.window is None:
            self.window = webview.create_window(
                self.TITLE, url=(Path(__file__).resolve().parent / "ui" / "index.html").as_uri(), width=240,
                height=HEIGHT, x=-20000, y=-20000, frameless=True, easy_drag=False, on_top=True, transparent=True,
                resizable=False, hidden=True, focus=False, min_size=(60, 20), js_api=api.for_section("counter"))
            round_hook(self.window, self.TITLE)
        return self.window

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="counter", daemon=True)
            self._thread.start()

    def is_on(self) -> bool:
        return self._on

    def set_enabled(self, on: bool, save: bool = True) -> None:
        with self._lock:
            if on == self._on:
                return
            self._on = on
        if save:
            self.layout.set_counter(enabled=on)
            self.layout.save()
        self._apply_sampler(on)
        if not on:
            self.fps.set_target(None)
            self._hide()
        self._wake.set()
        log.info("In-game counter %s", "on" if on else "off")

    def toggle(self) -> None:
        self.set_enabled(not self._on)

    def apply_settings(self, enabled: Any = None, corner: Any = None, items: Any = None, show_tech: Any = None) -> bool:
        if not self.layout.set_counter(enabled, corner, items, show_tech):
            return False
        self.layout.save()
        if enabled is not None:
            self.set_enabled(bool(enabled), save=False)
        self._wake.set()
        return True

    def _apply_sampler(self, on: bool) -> None:
        """While the counter shows, the cheap health sample runs every couple of seconds even with the overlay hidden."""
        try:
            base = self._base_watch
            period = min(base, SENSOR_PERIOD_S) if base > 0 else SENSOR_PERIOD_S
            self._sampler.set_watch_interval(period if on else base)
        except Exception:  # noqa: BLE001
            log.debug("Could not change the sampling period", exc_info=True)

    def shutdown(self) -> None:
        self._stop.set()
        self._wake.set()
        self.fps.stop()

    # --- loop
    def _loop(self) -> None:  # pragma: no cover - thread, Windows
        while not self._stop.is_set():
            if not self._on:
                self._wake.wait()
                self._wake.clear()
                continue
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.debug("Counter tick failed", exc_info=True)
            self._wake.wait(LOOP_S)
            self._wake.clear()

    def tick(self) -> None:  # pragma: no cover - Windows
        from . import screen

        rect, mon, cls, pid = screen.foreground_info()
        if pid != os.getpid() and not (pid and self._probe.is_lossless(pid)):  # own / Lossless Scaling window in front: keep
            target = choose_target(rect, mon, cls, pid, os.getpid(), self.cfg.counter.any_window)
            name, ls = None, ()
            if target is not None and self._probe.active(mon):
                name = self._game_name(target)
                ls = (LS_EXE,) if name else ()
            self.fps.set_target(target, name, ls)
        s = self.settings()
        data = payload(s, self.fps.state(), self._sample(), time.strftime("%H:%M"))
        with self._lock:
            self._payload = data
        area = mon if (mon and self.fps.target() is not None and tuple(rect or ()) == tuple(mon)) else None
        self._place(s["corner"], area or screen.work_area(), strip_size(data["items"]))

    def _game_name(self, pid: int) -> str | None:  # pragma: no cover - Windows
        if pid not in self._game_names:
            self._game_names = {pid: self._probe._names(pid)}  # one entry: the current game
        return self._game_names[pid] or None

    def _place(self, corner: str, area: tuple[int, int, int, int], size: tuple[int, int]) -> None:  # pragma: no cover
        import ctypes

        from . import screen

        hwnd = screen.find_window(self.TITLE)
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        try:
            scale = (user32.GetDpiForWindow(ctypes.c_void_p(hwnd)) or 96) / 96.0
        except Exception:  # noqa: BLE001
            scale = 1.0
        w, h = round(size[0] * scale), round(size[1] * scale)
        x, y = counter_position(corner, area, w, h, round(MARGIN * scale))
        first = self._placed is None
        if first:
            screen.hide_from_taskbar(hwnd)  # before the first show
            screen.set_click_through(hwnd, True, self._ct_saved)  # always click-through, never activated
        # HWND_TOPMOST again every second (a borderless game may sit above), SWP_NOACTIVATE; never SWP_SHOWWINDOW
        screen._u32().SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), x, y, w, h, 0x0010)
        self._placed = (x, y, w, h)
        if first or not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            user32.ShowWindow(ctypes.c_void_p(hwnd), 4)  # SW_SHOWNOACTIVATE

    def _hide(self) -> None:  # pragma: no cover - Windows
        try:
            import ctypes

            from . import screen

            hwnd = screen.find_window(self.TITLE)
            if hwnd:
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 0)
            self._placed = None
        except Exception:  # noqa: BLE001
            log.debug("Hiding the counter failed", exc_info=True)

    def destroy(self) -> None:  # pragma: no cover - GUI
        self.shutdown()
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:  # noqa: BLE001
            log.debug("Could not close the counter window", exc_info=True)
