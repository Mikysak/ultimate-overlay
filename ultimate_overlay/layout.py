"""Layout of the overlay: one combined panel or separate section widgets, each lockable at a place on screen.
Pure logic, no GUI. Saved in `data/layout.json` (git-ignored), never in config.toml."""
from __future__ import annotations

import json
import logging
import math
import os
import time
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT
from .i18n import choices, t

log = logging.getLogger(__name__)

LAYOUT_FILE = ROOT / "data" / "layout.json"
MODES = ("panel", "sections")
MIN_W, MIN_H = 160, 40  # MIN_H is also the smallest height a fitted widget (e.g. the clock) may have
MAX_COORD = 1_000_000

Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class SectionSpec:
    title: str
    w: int  # default size in physical pixels
    h: int


# Order = order of the default stacking. The ids are the only values the page may ask for (`?section=<id>`).
SECTIONS: dict[str, SectionSpec] = {
    "clock": SectionSpec("Clock", 340, 64),  # 4. 12. 2026: at 284-300 px the date wrapped onto three lines
    "media": SectionSpec("Now playing", 420, 250),
    "sensors": SectionSpec("PC performance", 420, 640),
    "health": SectionSpec("Hardware status", 420, 200),
    "jarvis": SectionSpec("Jarvis", 420, 210),
}


def clamp_fit(height: object, limit: int = 10_000) -> int | None:
    """A content height asked by a page, as a whole number of pixels within [MIN_H, limit]; None when it is not
    a finite number (bool, NaN, strings... are refused)."""
    if isinstance(height, bool) or not isinstance(height, (int, float)) or not math.isfinite(height):
        return None
    return int(max(MIN_H, min(math.ceil(height), max(MIN_H, int(limit)))))


def fit_rect(rect: "Rect", height: object, monitors: list["Rect"]) -> "Rect | None":
    """`rect` with the height asked by the page: the width and the top-left corner stay, only a window that would
    leave its monitor (or be taller than its work area) is moved up / shortened. None for an invalid height."""
    h = clamp_fit(height)
    if h is None:
        return None
    x, y, w, _ = rect
    return clamp_to_monitors((x, y, w, h), monitors)


def valid_section(value: object) -> str | None:
    """The section id when `value` is a known one, else None (unknown sections are refused everywhere)."""
    return value if isinstance(value, str) and value in SECTIONS else None


PAGE_SECTIONS = (*SECTIONS, "counter")  # ids a window page may be opened for ("counter" = the in-game mini counter)


def valid_page(value: object) -> str | None:
    """Like `valid_section`, plus the mini counter window (which is not a layout section: no lock, no layout slot)."""
    return value if isinstance(value, str) and value in PAGE_SECTIONS else None


def valid_mode(value: object) -> str | None:
    return value if isinstance(value, str) and value in MODES else None


@dataclass
class SectionState:
    enabled: bool = True
    x: int | None = None  # None = never placed: the default flow position is used
    y: int | None = None
    w: int = 0  # 0 = default size
    h: int = 0
    locked: bool = False

    def to_json(self) -> dict:
        return {"enabled": self.enabled, "x": self.x, "y": self.y, "w": self.w, "h": self.h, "locked": self.locked}


def _int(v: object, lo: int, hi: int) -> int | None:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        return None
    return v


def _section_from_json(data: object) -> SectionState:
    st = SectionState()
    if not isinstance(data, dict):
        return st
    if isinstance(data.get("enabled"), bool):
        st.enabled = data["enabled"]
    if isinstance(data.get("locked"), bool):
        st.locked = data["locked"]
    x, y = _int(data.get("x"), -MAX_COORD, MAX_COORD), _int(data.get("y"), -MAX_COORD, MAX_COORD)
    if x is not None and y is not None:
        st.x, st.y = x, y
    st.w = _int(data.get("w"), MIN_W, 10_000) or 0
    st.h = _int(data.get("h"), MIN_H, 10_000) or 0
    return st


def _counter_from_json(data: object) -> dict:
    from .counter import ITEMS_VERSION, migrate_items, valid_corner, valid_items

    out: dict = {}
    if isinstance(data, dict):
        if isinstance(data.get("enabled"), bool):
            out["enabled"] = data["enabled"]
        if valid_corner(data.get("corner")):
            out["corner"] = data["corner"]
        items = valid_items(data.get("items"))
        if items is not None:
            if data.get("items_v") != ITEMS_VERSION:  # once: the old default set becomes the new default
                items = migrate_items(items)
            out["items"] = items
            out["items_v"] = ITEMS_VERSION
        if isinstance(data.get("show_tech"), bool):
            out["show_tech"] = data["show_tech"]
        if isinstance(data.get("locked"), bool):
            out["locked"] = data["locked"]
        x, y = _int(data.get("x"), -MAX_COORD, MAX_COORD), _int(data.get("y"), -MAX_COORD, MAX_COORD)
        if x is not None and y is not None:  # where the user dragged it (physical pixels, like the sections)
            out["x"], out["y"] = x, y
    return out


def clamp_to_monitors(rect: Rect, monitors: list[Rect]) -> Rect:
    """Move (and shrink when needed) `rect` fully onto the monitor it overlaps most (nearest one when it overlaps
    none, e.g. its monitor was unplugged). `monitors` are work areas (left, top, right, bottom)."""
    if not monitors:
        return rect
    x, y, w, h = rect

    def overlap(m: Rect) -> int:
        return max(0, min(x + w, m[2]) - max(x, m[0])) * max(0, min(y + h, m[3]) - max(y, m[1]))

    def distance(m: Rect) -> float:
        cx, cy = x + w / 2, y + h / 2
        return abs(cx - (m[0] + m[2]) / 2) + abs(cy - (m[1] + m[3]) / 2)

    best = max(monitors, key=lambda m: (overlap(m), -distance(m)))
    left, top, right, bottom = best
    w = max(1, min(w, right - left))
    h = max(1, min(h, bottom - top))
    return max(left, min(x, right - w)), max(top, min(y, bottom - h)), w, h


def default_flow(ids: list[str], sizes: dict[str, tuple[int, int]], area: Rect, margin: int = 12,
                 gap: int = 10) -> dict[str, tuple[int, int]]:
    """Positions for sections that have none: stacked down the right edge of `area`, a new column to the left
    when the next one would not fit."""
    left, top, right, bottom = area
    out: dict[str, tuple[int, int]] = {}
    col_right, y, col_w = right - margin, top + margin, 0
    for sid in ids:
        w, h = sizes[sid]
        if y > top + margin and y + h > bottom - margin:  # next column
            col_right -= col_w + gap
            y, col_w = top + margin, 0
        out[sid] = (col_right - w, y)
        y += h + gap
        col_w = max(col_w, w)
    return out


class Layout:
    """Mode + per-section state. Thread safe; saving never raises."""

    def __init__(self, path: Path | str = LAYOUT_FILE, mode: str = "panel") -> None:
        self.path = Path(path)
        self.mode = valid_mode(mode) or "panel"
        self.sections: dict[str, SectionState] = {sid: SectionState() for sid in SECTIONS}
        self.language: str | None = None  # chosen in the overlay ("en" | "cs" | "auto"); None = [ui] language
        self.panel_h = 0  # fitted height of the combined panel (0 = full height of the work area)
        self.counter: dict = {}  # choices made in the overlay for the mini counter: enabled / corner / items
        self._lock = threading.RLock()

    # --- persistence
    def load(self) -> "Layout":
        """Read the file; a missing or broken one leaves the defaults (and the configured mode)."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self
        if not isinstance(data, dict):
            return self
        with self._lock:
            mode = valid_mode(data.get("mode"))
            if mode:
                self.mode = mode
            lang = data.get("language")
            self.language = lang if isinstance(lang, str) and lang in choices() else None
            ph = _int(data.get("panel_h"), MIN_H, 10_000)
            self.panel_h = ph or 0
            self.counter = _counter_from_json(data.get("counter"))
            raw = data.get("sections")
            if isinstance(raw, dict):
                for sid in SECTIONS:  # unknown keys in the file are ignored
                    if sid in raw:
                        self.sections[sid] = _section_from_json(raw[sid])
        return self

    def save(self) -> bool:
        # The whole write happens under the lock: two threads (the counter loop and a UI call) used to write the same
        # .tmp at once and os.replace failed with WinError 32. A reader (antivirus, indexer) can still hold the target
        # for a moment, so the replace is retried briefly.
        with self._lock:
            doc = {"version": 1, "mode": self.mode, "panel_h": self.panel_h, "language": self.language, "counter": dict(self.counter), "sections": {s: st.to_json() for s, st in self.sections.items()}}
            tmp = self.path.with_name(self.path.name + ".tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
                for attempt in range(5):
                    try:
                        os.replace(tmp, self.path)
                        return True
                    except PermissionError:
                        if attempt == 4:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            except OSError:
                log.warning("Could not save the layout (%s)", self.path, exc_info=True)
            return False

    # --- changes (each returns False for an unknown section / value)
    def set_mode(self, mode: object) -> bool:
        m = valid_mode(mode)
        if m is None:
            return False
        with self._lock:
            self.mode = m
        return True

    def set_language(self, lang: object) -> bool:
        if not isinstance(lang, str) or lang not in choices():
            return False
        with self._lock:
            self.language = lang
        return True

    def set_counter(self, enabled: object = None, corner: object = None, items: object = None,
                    show_tech: object = None, locked: object = None) -> bool:
        """Remember the mini counter choices (None = leave as is). False when a value is invalid (nothing changes)."""
        from .counter import ITEMS_VERSION, valid_corner, valid_items

        new: dict = {}
        if enabled is not None:
            if not isinstance(enabled, bool):
                return False
            new["enabled"] = enabled
        if corner is not None:
            if valid_corner(corner) is None:
                return False
            new["corner"] = corner
        if items is not None:
            ok = valid_items(items)
            if ok is None:
                return False
            new["items"] = ok
            new["items_v"] = ITEMS_VERSION
        if show_tech is not None:
            if not isinstance(show_tech, bool):
                return False
            new["show_tech"] = show_tech
        if locked is not None:
            if not isinstance(locked, bool):
                return False
            new["locked"] = locked
        with self._lock:
            self.counter.update(new)
        return True

    def set_counter_position(self, x: object, y: object) -> bool:
        """Remember where the user dragged the counter (False for anything but two sane integers)."""
        xi, yi = _int(x, -MAX_COORD, MAX_COORD), _int(y, -MAX_COORD, MAX_COORD)
        if xi is None or yi is None:
            return False
        with self._lock:
            self.counter["x"], self.counter["y"] = xi, yi
        return True

    def clear_counter_position(self) -> bool:
        """Forget the dragged place: the counter goes back to the chosen corner. True when there was one."""
        with self._lock:
            had = "x" in self.counter or "y" in self.counter
            self.counter.pop("x", None)
            self.counter.pop("y", None)
        return had

    def set_locked(self, section: object, locked: object) -> bool:
        sid = valid_section(section)
        if sid is None or not isinstance(locked, bool):
            return False
        with self._lock:
            self.sections[sid].locked = locked
        return True

    def set_enabled(self, section: object, enabled: object) -> bool:
        sid = valid_section(section)
        if sid is None or not isinstance(enabled, bool):
            return False
        with self._lock:
            self.sections[sid].enabled = enabled
        return True

    def set_rect(self, section: str, x: int, y: int, w: int, h: int) -> bool:
        sid = valid_section(section)
        if sid is None or w < MIN_W or h < MIN_H:
            return False
        with self._lock:
            st = self.sections[sid]
            st.x, st.y, st.w, st.h = int(x), int(y), int(w), int(h)
        return True

    def set_height(self, section: object, height: object) -> bool:
        """Remember the fitted height of a section (the width and place stay). True when it changed."""
        sid, h = valid_section(section), clamp_fit(height)
        if sid is None or h is None:
            return False
        with self._lock:
            st = self.sections[sid]
            changed = st.h != h
            st.h = h
        return changed

    def set_panel_height(self, height: object) -> bool:
        h = clamp_fit(height)
        if h is None:
            return False
        with self._lock:
            changed = self.panel_h != h
            self.panel_h = h
        return changed

    # --- queries
    def is_locked(self, section: str) -> bool:
        with self._lock:
            return self.sections[section].locked

    def enabled_ids(self) -> list[str]:
        with self._lock:
            return [s for s in SECTIONS if self.sections[s].enabled]

    def size(self, section: str) -> tuple[int, int]:
        spec = SECTIONS[section]
        with self._lock:
            st = self.sections[section]
            return st.w or spec.w, st.h or spec.h

    def info(self) -> dict:
        """What the page shows (titles, enabled, locked)."""
        with self._lock:
            return {"mode": self.mode,
                    "sections": [{"id": s, "title": t("section." + s), "enabled": st.enabled, "locked": st.locked}
                                 for s, st in self.sections.items()]}

    def plan(self, monitors: list[Rect], area: Rect, margin: int = 12) -> dict[str, Rect]:
        """Where every enabled section goes on the screens as they are now: the saved place clamped onto a
        connected monitor, else the default flow position."""
        ids = self.enabled_ids()
        sizes = {s: self.size(s) for s in ids}
        flow = default_flow([s for s in ids if self.sections[s].x is None], sizes, area, margin)
        out: dict[str, Rect] = {}
        for sid in ids:
            w, h = sizes[sid]
            st = self.sections[sid]
            x, y = (st.x, st.y) if st.x is not None and st.y is not None else flow[sid]
            out[sid] = clamp_to_monitors((x, y, w, h), monitors or [area])
        return out
