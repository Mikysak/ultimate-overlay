"""Win32 helpers for screen geometry and window placement (typed prototypes on a private WinDLL)."""
from __future__ import annotations

from .placement import Rect

_user32 = None


def _u32():  # pragma: no cover - Windows only
    """user32 with typed prototypes; a private WinDLL so the shared ctypes.windll.user32 stays untouched."""
    global _user32
    if _user32 is None:
        import ctypes
        from ctypes import wintypes

        u = ctypes.WinDLL("user32")
        u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        u.SystemParametersInfoW.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = ctypes.c_void_p
        u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        _user32 = u
    return _user32


def work_area() -> Rect:  # pragma: no cover - Windows only
    """(left, top, right, bottom) of the primary monitor without the taskbar, as it is *now*."""
    import ctypes
    from ctypes import wintypes

    u = _u32()
    rect = wintypes.RECT()
    if u.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def virtual_bounds() -> Rect:  # pragma: no cover - Windows only
    """(left, top, right, bottom) of the desktop spanning all monitors."""
    u = _u32()
    x, y, w, h = (u.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # SM_[XY]VIRTUALSCREEN, SM_CX/CYVIRTUALSCREEN
    return x, y, x + w, y + h


def monitor_work_areas() -> list[Rect]:  # pragma: no cover - Windows only
    """Work areas (without taskbars) of all monitors connected right now."""
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    u = ctypes.WinDLL("user32")
    out: list[Rect] = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.RECT),
                                wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _lparam):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if u.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
            r = info.rcWork
            out.append((r.left, r.top, r.right, r.bottom))
        return True

    u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
    u.EnumDisplayMonitors.argtypes = [ctypes.c_void_p, ctypes.c_void_p, proc_t, wintypes.LPARAM]
    u.EnumDisplayMonitors(None, None, proc_t(cb), 0)
    return out


def find_window(title: str) -> int:  # pragma: no cover - Windows only
    return int(_u32().FindWindowW(None, title) or 0)


def window_rect(hwnd: int) -> Rect | None:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if hwnd and _u32().GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def place_window(hwnd: int, x: int, y: int, w: int, h: int) -> bool:  # pragma: no cover - Windows only
    """Move and resize in one call, without activating and without touching the z-order or visibility."""
    import ctypes

    # SWP_NOZORDER | SWP_NOACTIVATE
    return bool(_u32().SetWindowPos(ctypes.c_void_p(hwnd), None, x, y, w, h, 0x0004 | 0x0010))


WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000


def toolwindow_style(ex: int) -> int:
    """Extended style of a window without a taskbar button and without an Alt+Tab entry."""
    return (int(ex) | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW


def hide_from_taskbar(hwnd: int) -> bool:  # pragma: no cover - Windows only
    """The overlay runs in the background: no taskbar button, no Alt+Tab entry (user's decision 4. 12. 2026). Takes
    effect at the next show of a hidden window (the widgets are always hidden before they are shown)."""
    if not hwnd:
        return False
    import ctypes

    u = _u32()
    u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    ex = u.GetWindowLongW(ctypes.c_void_p(hwnd), -20)  # GWL_EXSTYLE
    new = toolwindow_style(ex & 0xFFFFFFFF)
    if new != ex & 0xFFFFFFFF:
        u.SetWindowLongW(ctypes.c_void_p(hwnd), -20, ctypes.c_long(new - (1 << 32) if new >= 1 << 31 else new).value)
    return True


def round_window(hwnd: int, border: int = 0x00806F1F) -> bool:  # pragma: no cover - Windows only
    """Windows 11 rounds the frameless window itself (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND, 8 px) and draws
    a 1 px HUD border (COLORREF 0x00BBGGRR of #1F6F80). WinForms only fakes the transparency: under the page's rounded
    corners its white back colour showed (4. 12. 2026). False on Windows 10 / no window."""
    if not hwnd:
        return False
    import ctypes
    from ctypes import wintypes

    ok = False
    for attr, value in ((33, 2), (34, border)):
        v = ctypes.c_int(value)
        try:
            ok = ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(v), 4) == 0 or ok
        except Exception:  # noqa: BLE001
            pass
    return ok


# --- click-through while a game is in the foreground
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x08000000
# Full-screen windows that are not games: desktop / shell, the snipping overlay (Win+Shift+S - a screenshot of the
# counter once switched the measured "game" and showed 0 FPS), task switcher, lock / start / search hosts.
SHELL_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
                           "MultitaskingViewFrame", "ForegroundStaging", "LockScreenControllerProxyWindow"})


def is_game_window(rect: Rect | None, monitor: Rect | None, class_name: str, pid: int, own_pid: int) -> bool:
    """A foreground window that covers its whole monitor (fullscreen / borderless), is not the desktop or the shell
    and does not belong to the overlay itself."""
    if rect is None or monitor is None or pid == own_pid or class_name in SHELL_CLASSES:
        return False
    return tuple(rect) == tuple(monitor)


def covers(rect: Rect | None, monitor: Rect | None, slack: int = 2) -> bool:
    """The window rectangle spans the whole monitor (a few pixels of slack for borders / rounding)."""
    if rect is None or monitor is None:
        return False
    return (rect[0] <= monitor[0] + slack and rect[1] <= monitor[1] + slack
            and rect[2] >= monitor[2] - slack and rect[3] >= monitor[3] - slack)


def covering_window_pids(monitor: Rect | None) -> set[int]:  # pragma: no cover - Windows only
    """Process ids that own a visible top-level window covering `monitor` (Lossless Scaling's output window)."""
    import ctypes
    from ctypes import wintypes

    if monitor is None:
        return set()
    u = ctypes.WinDLL("user32")
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    found: set[int] = set()
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        try:
            if u.IsWindowVisible(hwnd):
                r = wintypes.RECT()
                if u.GetWindowRect(hwnd, ctypes.byref(r)) and covers((r.left, r.top, r.right, r.bottom), monitor):
                    pid = wintypes.DWORD(0)
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    found.add(int(pid.value))
        except Exception:  # noqa: BLE001
            pass
        return True

    u.EnumWindows(proto(cb), 0)
    return found


def mostly_covers(rect: Rect | None, monitor: Rect | None, fraction: float = 0.9) -> bool:
    """`rect` overlaps at least `fraction` of the monitor's area (a borderless game with a few odd pixels)."""
    if rect is None or monitor is None:
        return False
    area = max(1, (monitor[2] - monitor[0]) * (monitor[3] - monitor[1]))
    w = min(rect[2], monitor[2]) - max(rect[0], monitor[0])
    h = min(rect[3], monitor[3]) - max(rect[1], monitor[1])
    return w > 0 and h > 0 and (w * h) / area >= fraction


def process_window_visible(pid: int, monitor: Rect | None, cover: bool = True) -> bool:  # pragma: no cover - Windows only
    """Does process `pid` still own a visible, not minimised, not cloaked top-level window (mostly covering `monitor`
    when `cover`)? A Lossless Scaling window above the game does not matter: the game's own window is still visible."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32")
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.IsIconic.argtypes = [ctypes.c_void_p]
    u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    except OSError:
        dwm = None
    found = [False]
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        try:
            owner = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if int(owner.value) != pid or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
                return True
            if dwm is not None:
                cloaked = wintypes.DWORD(0)  # DWMWA_CLOAKED = 14: on another virtual desktop
                if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
                    return True
            r = wintypes.RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(r)):
                return True
            if not cover or mostly_covers((r.left, r.top, r.right, r.bottom), monitor):
                found[0] = True
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    u.EnumWindows(proto(cb), 0)
    return found[0]


def click_through_style(ex: int) -> tuple[int, bool]:
    """(new extended style, window was already layered). The caller sets LWA_ALPHA only for a window that was not."""
    ex = int(ex) & 0xFFFFFFFF
    new = ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    return toolwindow_style(new), bool(ex & WS_EX_LAYERED)


def counter_style(ex: int, click_through: bool) -> tuple[int, bool]:
    """Extended style of the mini counter: never activated, no taskbar button, layered; mouse-transparent only while
    `click_through` (a game is in front). (new style, window was already layered)."""
    ex = int(ex) & 0xFFFFFFFF
    new = ex | WS_EX_LAYERED | WS_EX_NOACTIVATE
    new = new | WS_EX_TRANSPARENT if click_through else new & ~WS_EX_TRANSPARENT
    return toolwindow_style(new), bool(ex & WS_EX_LAYERED)


def restore_style(original: int) -> int:
    """The remembered style, still without a taskbar button."""
    return toolwindow_style(int(original) & 0xFFFFFFFF)


def foreground_info() -> tuple[Rect | None, Rect | None, str, int]:  # pragma: no cover - Windows only
    """(window rect, rect of its monitor, class name, process id) of the foreground window; Nones when there is none."""
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    u.MonitorFromWindow.restype = ctypes.c_void_p
    u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
    u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u.GetClassNameW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None, None, "", 0
    rect = wintypes.RECT()
    wrect = (rect.left, rect.top, rect.right, rect.bottom) if u.GetWindowRect(hwnd, ctypes.byref(rect)) else None
    mrect = None
    hmon = u.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and u.GetMonitorInfoW(hmon, ctypes.byref(info)):
        m = info.rcMonitor
        mrect = (m.left, m.top, m.right, m.bottom)
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return wrect, mrect, buf.value, int(pid.value)


def set_click_through(hwnd: int, on: bool, remembered: dict[int, int]) -> bool:  # pragma: no cover - Windows only
    """Switch one window. ON: remember its style (first time only) and add LAYERED|TRANSPARENT|NOACTIVATE; the layered
    attributes are set (LWA_ALPHA 255) only for a window that was not layered - a colour-key layered window must keep
    its own. OFF: restore the remembered style."""
    if not hwnd:
        return False
    import ctypes

    u = _u32()
    u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    u.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32]
    h = ctypes.c_void_p(hwnd)

    def put(value: int) -> None:
        u.SetWindowLongW(h, -20, ctypes.c_long(value - (1 << 32) if value >= 1 << 31 else value).value)
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED: apply the new style
        u.SetWindowPos(h, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)

    current = u.GetWindowLongW(h, -20) & 0xFFFFFFFF
    if on:
        if hwnd not in remembered:
            remembered[hwnd] = current
        new, was_layered = click_through_style(current)
        if new != current:
            put(new)
        if not (remembered[hwnd] & WS_EX_LAYERED) and not was_layered:
            u.SetLayeredWindowAttributes(h, 0, 255, 0x2)  # LWA_ALPHA
        return True
    if hwnd in remembered:
        put(restore_style(remembered.pop(hwnd)))
    return True


def set_counter_style(hwnd: int, click_through: bool) -> bool:  # pragma: no cover - Windows only
    """Apply `counter_style` to the counter window: it never takes the focus (so it can be dragged over the desktop
    without stealing it) and lets the mouse through only while `click_through`."""
    if not hwnd:
        return False
    import ctypes

    u = _u32()
    u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    u.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32]
    h = ctypes.c_void_p(hwnd)
    current = u.GetWindowLongW(h, -20) & 0xFFFFFFFF
    new, was_layered = counter_style(current, click_through)
    if new != current:
        u.SetWindowLongW(h, -20, ctypes.c_long(new - (1 << 32) if new >= 1 << 31 else new).value)
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED: apply the new style
        u.SetWindowPos(h, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    if not was_layered:
        u.SetLayeredWindowAttributes(h, 0, 255, 0x2)  # LWA_ALPHA
    return True


def refresh_rate(monitor: Rect | None) -> float | None:  # pragma: no cover - Windows only
    """Current refresh rate (Hz) of the monitor whose rectangle is `monitor` (None when it cannot be read)."""
    import ctypes
    from ctypes import wintypes

    if monitor is None:
        return None
    try:
        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD), ("szDevice", ctypes.c_wchar * 32)]

        class DEVMODEW(ctypes.Structure):
            _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wintypes.WORD),
                        ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
                        ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                        ("pad1", ctypes.c_byte * 16), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                        ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                        ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32),
                        ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                        ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                        ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
                        ("pad2", ctypes.c_byte * 28)]

        u = ctypes.WinDLL("user32")
        u.MonitorFromPoint.restype = wintypes.HANDLE
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        hmon = u.MonitorFromPoint(wintypes.POINT((monitor[0] + monitor[2]) // 2, (monitor[1] + monitor[3]) // 2), 2)
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if not u.GetMonitorInfoW(wintypes.HANDLE(hmon), ctypes.byref(info)):
            return None
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not u.EnumDisplaySettingsW(info.szDevice, -1, ctypes.byref(dm)):
            return None
        hz = int(dm.dmDisplayFrequency)
        return float(hz) if hz > 1 else None
    except Exception:  # noqa: BLE001
        return None
