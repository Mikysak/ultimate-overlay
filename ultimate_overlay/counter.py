"""The in-game mini counter: a small topmost strip (FPS, temperatures, GPU load, clock) that is shown and hidden with
the overlay, never takes the focus, can be dragged / locked like a section widget and lets the mouse through while a
game is in front. Pure logic first (settings, texts, geometry), then `CounterManager`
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
from .layout import clamp_to_monitors

log = logging.getLogger(__name__)

ITEMS = ("fps", "fps_low", "cpu_temp", "gpu_temp", "gpu_load", "clock")  # also the order on the strip
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
SENSOR_PERIOD_S = 2.0  # the health watch samples at least this often while the counter is visible
LOOP_S = 1.0
HEIGHT = 48  # logical pixels: card with a label line over a value line (5 px padding + 1 px border each side)
CHAR_PX, LABEL_PX, PAD_PX = 10, 7, 23  # mono 16 px value char, 9 px spaced caps label char, padding + divider per item
SUB_CHAR_PX, SUB_GAP_PX, WARN_MIN_PX = 6, 6, 84  # 10 px mono "real 71" sub-slot of the FPS cell, gap before it, room for a wrapped warning
FPS_DIGITS, REAL_DIGITS, MAX_FPS = 4, 3, 9999
# The width of every cell is RESERVED for its worst case so the strip never changes size or shifts with the readings:
# characters of the value line (and the label line, from the active language) per item.
VALUE_CHARS = {"fps_low": 4, "cpu_temp": 5, "gpu_temp": 5, "gpu_load": 4, "clock": 5}  # 9999, 100°C, 100%, 00:00
LABEL_KEYS = {"fps_low": "counter.low", "cpu_temp": "counter.cpu", "gpu_temp": "counter.gpu", "gpu_load": "counter.gpu_load"}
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


def saved_position(saved: dict) -> tuple[int, int] | None:
    """Where the user dragged the counter (physical pixels), None = never moved: it sits in the chosen corner."""
    x, y = saved.get("x"), saved.get("y")
    return (x, y) if isinstance(x, int) and isinstance(y, int) and not isinstance(x, bool) and not isinstance(y, bool) else None


def main_gpu(sample: dict | None) -> dict | None:
    """The GPU the counter shows: the one with the most memory (light samples have no memory size: the first)."""
    gpus = [g for g in (sample or {}).get("gpus") or [] if isinstance(g, dict)]
    return max(gpus, key=lambda g: g.get("mem_total_mb") or 0, default=None)


def _deg(value: object) -> str:
    return f"{value:.0f}°C" if isinstance(value, (int, float)) and not isinstance(value, bool) else "–"


def tech_tag(techs: tuple[str, ...]) -> str:
    """`DLSS FG + LSFG` for the layers seen (innermost first); `FG` when only the fact is known."""
    return " + ".join(TECH_LABELS.get(k, "FG") for k in techs) or "FG"


def _whole(value: float, cap: int) -> str:
    return str(min(max(int(round(value)), 0), cap))


def tag_chars() -> int:
    """Characters of the longest FPS label `FPS · <tech> [+ <tech>]` (the two longest stacked technologies)."""
    longest = sorted((len(v) for v in TECH_LABELS.values()), reverse=True)[:2]
    return len("FPS · ") + sum(longest) + (3 if len(longest) > 1 else 0)


def item_width(item: str, show_tech: bool = True) -> int:
    """Fixed width (logical px, padding included) of one cell: its worst case in the active language, independent of
    the current reading. The FPS cell is [4 digits][small "real 999" slot] under a label line that may carry the tag."""
    if item == "fps":
        content = FPS_DIGITS * CHAR_PX + SUB_GAP_PX + (len(t("counter.real")) + 1 + REAL_DIGITS) * SUB_CHAR_PX
        if show_tech:
            content = max(content, tag_chars() * LABEL_PX)
        return max(content, WARN_MIN_PX) + PAD_PX
    key = LABEL_KEYS.get(item)
    label = len(t(key)) * LABEL_PX if key else 0
    return max(label, VALUE_CHARS.get(item, 5) * CHAR_PX) + PAD_PX


def fps_item(state: FpsState, show_tech: bool = True) -> dict:
    """The FPS item: the displayed FPS as the value and, with frame generation, `real 71` in a fixed sub-slot next to it
    (`sub_label` / `sub`); or why there is no number. The technology tag goes after the label (`FPS · DLSS FG + LSFG`)
    unless the user turned it off."""
    if state.status == "permission":
        return {"id": "fps", "label": "", "value": t("counter.fps.permission"), "warn": True, "wrap": True}
    if state.status == "missing":
        return {"id": "fps", "label": "", "value": t("counter.fps.missing"), "warn": True, "wrap": True}
    r = state.reading
    if state.status != "ok" or r.displayed is None:
        return {"id": "fps", "label": t("counter.fps"), "value": "–"}
    row = {"id": "fps", "label": t("counter.fps"), "value": _whole(r.displayed, MAX_FPS)}
    if r.generated and r.real is not None:
        row["sub_label"], row["sub"] = t("counter.real"), _whole(r.real, 10 ** REAL_DIGITS - 1)  # fixed sub-slot
        if show_tech:
            row["label"] += " · " + tech_tag(r.techs)
    return row


def build_items(items: list[str], fps: FpsState, sample: dict | None, clock: str, show_tech: bool = True) -> list[dict]:
    """What the strip shows, in order: [{id, label, value, w, warn?, sub?}] (texts already in the active language; `w` =
    the cell's fixed width, see `item_width`)."""
    sample = sample or {}
    gpu = main_gpu(sample)
    out: list[dict] = []
    for item in items:
        if item == "fps":
            out.append(fps_item(fps, show_tech))
        elif item == "fps_low":
            low = fps.reading.low1 if fps.status == "ok" else None
            out.append({"id": item, "label": t("counter.low"), "value": _whole(low, MAX_FPS) if low is not None else "–"})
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
    for row in out:
        row["w"] = item_width(row["id"], show_tech)
    return out


def strip_size(items: list[str], show_tech: bool = True) -> tuple[int, int]:
    """Window size in logical pixels for the ENABLED items: the sum of their fixed cell widths. It depends on the
    items, the language and `show_tech` only - never on the readings - so the window does not change size at runtime."""
    width = sum(item_width(i, show_tech) for i in items)
    return max(72, width + 20), HEIGHT


def counter_position(corner: str, area: tuple[int, int, int, int], w: int, h: int, margin: int) -> tuple[int, int]:
    """Top-left of a w x h window in `corner` of `area` (left, top, right, bottom)."""
    left, top, right, bottom = area
    x = left + margin if corner.endswith("left") else right - margin - w
    y = top + margin if corner.startswith("top") else bottom - margin - h
    return x, y


def pick_area(game_monitor: tuple[int, int, int, int] | None, remembered: tuple[int, int, int, int] | None,
              monitors: list[tuple[int, int, int, int]],
              fallback: tuple[int, int, int, int]) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int] | None]:
    """(area for the corner placement, monitor to remember). A game seen full-screen on `game_monitor` wins and is
    remembered; afterwards the counter keeps that monitor while the focus is anywhere else (never the momentary
    foreground window's monitor). A remembered monitor that is no longer connected is forgotten; only without any
    game seen so far `fallback` (the main work area) is used."""
    if game_monitor is not None:
        return game_monitor, game_monitor
    if remembered is not None:
        cx, cy = (remembered[0] + remembered[2]) // 2, (remembered[1] + remembered[3]) // 2
        if not monitors or any(m[0] <= cx < m[2] and m[1] <= cy < m[3] for m in monitors):
            return remembered, remembered
    return fallback, None


def counter_rect(saved: tuple[int, int] | None, corner: str, area: tuple[int, int, int, int], w: int, h: int,
                 margin: int, monitors: list[tuple[int, int, int, int]]) -> tuple[int, int]:
    """Top-left of the w x h counter window: the dragged place snapped onto a connected monitor (it may have been
    unplugged), else the chosen corner of `area`."""
    if saved is None:
        return counter_position(corner, area, w, h, margin)
    x, y, _, _ = clamp_to_monitors((saved[0], saved[1], w, h), monitors or [area])
    return x, y


def moved_by_user(rect: tuple[int, int, int, int] | None, placed: tuple[int, int, int, int] | None) -> bool:
    """The window is not where the last placement put it: the user dragged it (size changes are ours, not a drag)."""
    return rect is not None and placed is not None and (rect[0], rect[1]) != (placed[0], placed[1])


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
        self._on = False  # "Show the counter" (the widget is part of the overlay)
        self._hidden_by_overlay = False  # the main hotkey hid everything: the counter waits for the next showing
        self._game_monitor: tuple[int, int, int, int] | None = None  # monitor of the last game seen (corner placement)
        self._game = False  # a full-screen game is in front: the counter is click-through
        self._ct_state: bool | None = None  # click-through state last applied to the window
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
        saved = self.layout.counter
        return {**self.settings(), "items_all": list(ITEMS), "corners": list(CORNERS),
                "hotkey": self.cfg.counter.hotkey, "locked": bool(saved.get("locked", False)),
                "moved": saved_position(saved) is not None}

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
        """Enabled in Settings (the counter is part of the overlay); not the same as showing right now."""
        return self._on

    def visible(self) -> bool:
        """Shown right now: enabled and not hidden together with the overlay by the main hotkey."""
        return self._on and not self._hidden_by_overlay

    def set_enabled(self, on: bool, save: bool = True, reveal: bool = True) -> None:
        """The "Show the counter" switch (also the counter hotkey). Switching it on shows it right away, even over a
        hidden overlay (`reveal`); the startup passes False so that it waits for the first showing of the overlay."""
        with self._lock:
            if on and reveal:
                self._hidden_by_overlay = False
            if on == self._on:
                changed = False
            else:
                self._on, changed = on, True
        if changed and save:
            self.layout.set_counter(enabled=on)
            self.layout.save()
        self._refresh()
        if changed:
            log.info("In-game counter %s", "on" if on else "off")

    def set_overlay_visible(self, visible: bool) -> None:
        """The main hotkey (or Esc / the X of the last widget) shows or hides the overlay: the counter follows."""
        with self._lock:
            hidden = not visible
            if hidden == self._hidden_by_overlay:
                return
            self._hidden_by_overlay = hidden
        self._refresh()

    def toggle(self) -> None:
        """Ctrl+Shift+F, independent of the overlay: shown -> switched off (saved); not shown (off, or enabled but
        hidden with the overlay) -> switched on and shown right now."""
        self.set_enabled(not self.visible())

    def _refresh(self) -> None:
        """Bring the sampling, the FPS source and the window in line with `visible()`."""
        vis = self.visible()
        self._apply_sampler(vis)
        if not vis:
            self.fps.set_target(None)
            self._hide()
        self._wake.set()

    def apply_settings(self, enabled: Any = None, corner: Any = None, items: Any = None, show_tech: Any = None) -> bool:
        old_corner = self.layout.counter.get("corner")
        if not self.layout.set_counter(enabled, corner, items, show_tech):
            return False
        if corner is not None and corner != (old_corner or self.cfg.counter.corner):
            self.layout.clear_counter_position()  # a newly chosen corner means it: forget the dragged place
            self._placed = None
        self.layout.save()
        if enabled is not None:
            self.set_enabled(bool(enabled), save=False)
        self._wake.set()
        return True

    def set_locked(self, locked: bool) -> bool:
        """Lock the counter where it is (a pending drag is kept first) or let it be dragged again. Saved."""
        if not isinstance(locked, bool):
            return False
        if locked:
            self._remember_now()
        if not self.layout.set_counter(locked=locked):
            return False
        self.layout.save()
        try:
            if self.window is not None:
                self.window.evaluate_js("window.setLocked && window.setLocked(%s)" % ("true" if locked else "false"))
        except Exception:  # noqa: BLE001
            log.debug("Could not tell the counter page about the lock", exc_info=True)
        return True

    def reset_position(self) -> bool:
        """Settings -> "Reset position": forget the dragged place; the next tick snaps it to the chosen corner."""
        self.layout.clear_counter_position()
        self.layout.save()
        self._placed = None
        self._wake.set()
        return True

    def note_rect(self, rect: tuple[int, int, int, int] | None) -> bool:
        """The window is at `rect`. When that is not where we put it, the user dragged it: remember the new place
        (False for a locked counter - it is put back). True = it was a drag (do not move it now)."""
        if not moved_by_user(rect, self._placed) or self.layout.counter.get("locked", False):
            return False
        assert rect is not None and self._placed is not None
        if self.layout.set_counter_position(rect[0], rect[1]):
            self.layout.save()
            self._placed = (rect[0], rect[1], self._placed[2], self._placed[3])
        return True

    def _remember_now(self) -> None:  # pragma: no cover - Windows
        if self.window is None:  # this manager has no window of its own (nothing to read, never a stranger's)
            return
        try:
            from . import screen

            self.note_rect(screen.window_rect(screen.find_window(self.TITLE)))
        except Exception:  # noqa: BLE001
            log.debug("Saving the counter position failed", exc_info=True)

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
            if not self.visible():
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
        if pid != os.getpid():  # our own window in front says nothing about the game
            self._game = screen.is_game_window(rect, mon, cls, pid, os.getpid())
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
        game_mon = mon if (mon and self.fps.target() is not None and tuple(rect or ()) == tuple(mon)) else None
        area, self._game_monitor = pick_area(game_mon, self._game_monitor, screen.monitor_work_areas(), screen.work_area())
        self._place(s["corner"], area, strip_size(s["items"], s.get("show_tech", True)))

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
        first = self._placed is None
        if first:
            screen.hide_from_taskbar(hwnd)  # before the first show
        through = self._game and bool(self.cfg.window.click_through_in_game)
        if first or through != self._ct_state:  # never activated; mouse-transparent only while a game is in front
            screen.set_counter_style(hwnd, through)
            self._ct_state = through
        if self.note_rect(screen.window_rect(hwnd)):
            return  # the user is dragging it / just dropped it: the new place is saved, leave the window alone
        x, y = counter_rect(saved_position(self.layout.counter), corner, area, w, h, round(MARGIN * scale),
                            screen.monitor_work_areas())
        # HWND_TOPMOST again every second (a borderless game may sit above), SWP_NOACTIVATE; never SWP_SHOWWINDOW
        screen._u32().SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), x, y, w, h, 0x0010)
        self._placed = (x, y, w, h)
        if first or not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            user32.ShowWindow(ctypes.c_void_p(hwnd), 4)  # SW_SHOWNOACTIVATE

    def _hide(self) -> None:  # pragma: no cover - Windows
        try:
            import ctypes

            from . import screen

            self._remember_now()  # a drag in the last second is kept
            hwnd = screen.find_window(self.TITLE)
            if hwnd:
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 0)
            self._placed = None
            self._ct_state = None
        except Exception:  # noqa: BLE001
            log.debug("Hiding the counter failed", exc_info=True)

    def destroy(self) -> None:  # pragma: no cover - GUI
        self._remember_now()  # a drag in the last second survives quitting
        self.shutdown()
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:  # noqa: BLE001
            log.debug("Could not close the counter window", exc_info=True)
