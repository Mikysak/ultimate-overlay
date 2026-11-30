"""Global hotkeys (RegisterHotKey) and synthetic key presses (SendInput). Parsing is pure and testable."""
from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "shift": MOD_SHIFT, "win": MOD_WIN}
_MOD_VK = {MOD_ALT: 0x12, MOD_CONTROL: 0x11, MOD_SHIFT: 0x10, MOD_WIN: 0x5B}
_KEYS = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "pause": 0x13, "scrolllock": 0x91,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC,
    ".": 0xBE, "/": 0xBF,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64, "num5": 0x65, "num6": 0x66,
    "num7": 0x67, "num8": 0x68, "num9": 0x69, "num*": 0x6A, "num+": 0x6B, "num-": 0x6D,
}
VK_MEDIA = {"next": 0xB0, "prev": 0xB1, "stop": 0xB2, "play_pause": 0xB3}


def parse_hotkey(spec: str, need_modifier: bool = True) -> tuple[int, int]:
    """'ctrl+alt+o' -> (modifier mask, virtual key). Raises ValueError on anything unknown."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()] if spec.strip() != "+" else ["+"]
    mods, vk = 0, None
    for p in parts:
        if p in _MODS:
            mods |= _MODS[p]
        elif vk is not None:
            raise ValueError(f"zkratka smí mít jen jednu klávesu: {spec!r}")
        elif p in _KEYS:
            vk = _KEYS[p]
        elif len(p) == 1 and (p.isalpha() or p.isdigit()):
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
            vk = 0x70 + int(p[1:]) - 1
        else:
            raise ValueError(f"neznámá klávesa {p!r} ve zkratce {spec!r}")
    if vk is None or (need_modifier and not mods):
        raise ValueError(f"zkratka potřebuje modifikátor a klávesu: {spec!r}")
    return mods, vk


def hotkey_label(spec: str) -> str:
    names = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}
    return "+".join(names.get(p.strip().lower(), p.strip().upper() if len(p.strip()) == 1 else p.strip().capitalize())
                    for p in spec.split("+") if p.strip())


def key_sequence(spec: str) -> list[tuple[int, bool]]:
    """Virtual keys to press and release for `spec`: [(vk, down), ...] with modifiers held around the key."""
    mods, vk = parse_hotkey(spec, need_modifier=False)
    held = [v for m, v in _MOD_VK.items() if mods & m]
    return [(v, True) for v in held] + [(vk, True), (vk, False)] + [(v, False) for v in reversed(held)]


def send_keys(spec: str) -> None:  # pragma: no cover - synthesizes real input
    import ctypes

    user32 = ctypes.windll.user32
    for vk, down in key_sequence(spec):
        user32.keybd_event(vk, 0, 0 if down else 0x0002, 0)  # KEYEVENTF_KEYUP


def send_media_key(name: str) -> None:  # pragma: no cover - synthesizes real input
    import ctypes

    vk = VK_MEDIA[name]
    ctypes.windll.user32.keybd_event(vk, 0, 0x0001, 0)  # KEYEVENTF_EXTENDEDKEY
    ctypes.windll.user32.keybd_event(vk, 0, 0x0001 | 0x0002, 0)


class HotkeyThread(threading.Thread):
    """Registers global hotkeys and calls `callback(name)` on its own thread."""

    def __init__(self, bindings: dict[str, str], callback: Callable[[str], None]) -> None:
        super().__init__(name="hotkeys", daemon=True)
        self.bindings = {name: parse_hotkey(spec) for name, spec in bindings.items() if spec.strip()}
        self.callback = callback
        self.failed: list[str] = []
        self.ready = threading.Event()
        self._tid = 0

    def run(self) -> None:  # pragma: no cover - needs a Windows message loop
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        ids: dict[int, str] = {}
        for i, (name, (mods, vk)) in enumerate(self.bindings.items(), start=1):
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                ids[i] = name
            else:
                self.failed.append(name)
                log.warning("Zkratku %s se nepodařilo zaregistrovat (používá ji jiná aplikace?).", name)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in ids:  # WM_HOTKEY
                try:
                    self.callback(ids[msg.wParam])
                except Exception:  # noqa: BLE001
                    log.exception("Obsluha zkratky selhala")
        for i in ids:
            user32.UnregisterHotKey(None, i)

    def stop(self) -> None:  # pragma: no cover
        if self._tid:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
