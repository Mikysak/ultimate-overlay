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
