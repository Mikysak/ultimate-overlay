"""On-screen notification: a small always-on-top window that never takes the focus and lets clicks through,
so it cannot disturb a game. Shown without activation by Win32 calls (pywebview's own `show()` activates)."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from . import i18n
from .i18n import t
from .screen import work_area

log = logging.getLogger(__name__)

TITLE = "Ultimate Overlay – alert"
UI_FILE = Path(__file__).resolve().parent / "ui" / "banner.html"
WIDTH, MAX_LINES = 440, 4
HEAD_PX, LINE_PX, PAD_PX = 26, 22, 22  # must match ui/banner.html
ALPHA = 242  # of 255
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000


def banner_height(lines: int) -> int:
    return PAD_PX + HEAD_PX + LINE_PX * max(1, min(int(lines), MAX_LINES))


def banner_position(area: tuple[int, int, int, int], width: int, margin: int = 12) -> tuple[int, int]:
    """Top centre of the work area."""
    left, top, right, _bottom = area
    return left + max(0, (right - left - width) // 2), top + margin


def banner_payload(alerts: list[dict]) -> dict:
    """What the page renders: critical alerts first, at most MAX_LINES lines."""
    rows = sorted(alerts, key=lambda a: a.get("level") != "crit")
    crit = any(a.get("level") == "crit" for a in rows)
    lines = [{"level": a.get("level", "warn"), "text": str(a.get("text", ""))[:120]} for a in rows[:MAX_LINES]]
    more = len(rows) - len(lines)
    if more > 0:
        lines[-1] = {"level": "warn", "text": t("alert.more", n=more + 1)}
    return {"level": "crit" if crit else "warn", "title": t("alert.title.crit" if crit else "alert.title.warn"), "lang": i18n.language(),
            
            "lines": lines, "height": banner_height(len(lines))}


class Banner:  # pragma: no cover - GUI
    def __init__(self, seconds: float = 8.0, sound: bool = True) -> None:
        self.seconds, self.sound = float(seconds), bool(sound)
        self.window: Any = None
        self._hwnd = 0
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def create(self, webview: Any, area: tuple[int, int, int, int]) -> None:
        x, y = banner_position(area, WIDTH)
        self.window = webview.create_window(
            TITLE, url=UI_FILE.as_uri(), width=WIDTH, height=banner_height(1), x=x, y=y, frameless=True,
            easy_drag=False, on_top=True, resizable=False, hidden=True, focus=False, background_color="#14161c",
            min_size=(WIDTH, 40), shadow=False)  # the default minimum height (100) is taller than one line

    def _prepare(self) -> int:
        """Window handle with the click-through, no-focus styles applied (once)."""
        if self._hwnd:
            return self._hwnd
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, TITLE)
        if not hwnd:
            return 0
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        user32.SetLayeredWindowAttributes(hwnd, 0, ALPHA, 2)  # LWA_ALPHA
        try:  # Windows 11: rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(ctypes.c_int(2)), 4)
        except Exception:  # noqa: BLE001 - Windows 10
            pass
        self._hwnd = hwnd
        return hwnd

    def show(self, alerts: list[dict]) -> bool:
        """Show the alerts for `seconds` (replaces what is on screen). Safe from any thread."""
        if self.window is None or not alerts:
            return False
        import ctypes

        payload = banner_payload(alerts)
        with self._lock:
            try:
                self.window.evaluate_js("render(" + json.dumps(payload, ensure_ascii=False) + ")")
                hwnd = self._prepare()
                if not hwnd:
                    return False
                user32 = ctypes.windll.user32
                try:
                    scale = (user32.GetDpiForWindow(hwnd) or 96) / 96.0
                except Exception:  # noqa: BLE001
                    scale = 1.0
                w, h = round(WIDTH * scale), round(payload["height"] * scale)
                x, y = banner_position(work_area(), w)  # the screen as it is now, not at startup
                # HWND_TOPMOST (as a pointer: a bare -1 would be passed as a 32-bit int); SWP_NOACTIVATE.
                # Not SWP_SHOWWINDOW: it skips WM_SHOWWINDOW, WinForms then thinks the form is hidden and the
                # WebView paints nothing.
                user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, y, w, h, 0x0010)
                user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            except Exception:  # noqa: BLE001
                log.exception("Could not show the alert")
                return False
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(max(1.0, self.seconds), self.hide)
            self._timer.daemon = True
            self._timer.start()
        if self.sound:
            self._beep(payload["level"] == "crit")
        return True

    def hide(self) -> None:
        import ctypes

        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._hwnd:
                ctypes.windll.user32.ShowWindow(self._hwnd, 0)  # SW_HIDE

    def destroy(self) -> None:
        self.hide()
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:  # noqa: BLE001
            log.debug("Could not close the alert window", exc_info=True)

    @staticmethod
    def _beep(critical: bool) -> None:
        try:
            import winsound

            winsound.PlaySound("SystemHand" if critical else "SystemExclamation",
                               winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:  # noqa: BLE001 - no audio device
            log.debug("Alert sound failed", exc_info=True)
