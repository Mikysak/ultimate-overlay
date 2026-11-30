"""Where the panel goes: remembered position (state.json) or docked to the screen edge. Pure logic, no GUI."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)

STATE_FILE = ROOT / "state.json"
HEADER_PX = 56  # the top bar (clock + close button) must stay fully on screen so the panel can be grabbed
MIN_VISIBLE_W = 100  # ... and at least this much of its width
MIN_HEIGHT = 300

Rect = tuple[int, int, int, int]


def load_state(path: Path | str = STATE_FILE) -> tuple[int, int] | None:
    """Saved panel position (x, y) in physical pixels; None when missing, unreadable or malformed."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        x, y = data["x"], data["y"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        return None
    if abs(x) > 1_000_000 or abs(y) > 1_000_000:
        return None
    return x, y


def save_state(pos: tuple[int, int] | None, path: Path | str = STATE_FILE) -> bool:
    """Write the position (None deletes the file). Never raises; returns whether it worked."""
    p = Path(path)
    try:
        if pos is None:
            p.unlink(missing_ok=True)
            return True
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"x": int(pos[0]), "y": int(pos[1])}), encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:
        log.warning("Polohu panelu se nepodařilo uložit (%s)", p, exc_info=True)
        return False


def is_visible_enough(x: int, y: int, w: int, virtual: Rect) -> bool:
    """Is the top bar of a panel at (x, y) fully inside the virtual desktop with enough width on it?"""
    vl, vt, vr, vb = virtual
    if y < vt or y + HEADER_PX > vb:
        return False
    return min(x + w, vr) - max(x, vl) >= min(MIN_VISIBLE_W, w)


def choose_position(saved: tuple[int, int] | None, default_box: Rect, virtual: Rect, work_area: Rect) -> Rect:
    """(x, y, w, h) for the panel: the saved position when it is usable on the current screens, otherwise
    `default_box`. A custom position never lets the panel reach below the bottom of the work area."""
    dx, dy, w, h = default_box
    if saved is None:
        return default_box
    x, y = saved
    if not is_visible_enough(x, y, w, virtual):
        return default_box
    limit = work_area[3] if y < work_area[3] else virtual[3]  # work area of the primary monitor, else the desktop
    h2 = max(MIN_HEIGHT, min(h, limit - y))
    if y + h2 > limit:  # too close to the bottom for even the minimal height: move up instead
        y = max(virtual[1], limit - h2)
    return x, y, w, h2
