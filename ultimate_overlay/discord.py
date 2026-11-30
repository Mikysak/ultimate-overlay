"""Discord helpers that stay inside Discord's rules.

- Bring the Discord window forward and open its Quick Switcher (Ctrl+K) to jump to a chat.
- Press the user's own global Discord keybinds (mute / deafen).
- Post short messages through webhooks the user created for their channels.

Deliberately NOT here: reading or sending messages with the user's account token ("self-bot"). That breaks
Discord's Terms of Service and gets accounts banned.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

MAX_MESSAGE = 2000
_WEBHOOK_RE = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+$")


def valid_webhook(url: str) -> bool:
    """Only real Discord webhook URLs: the message must never be posted anywhere else."""
    return bool(_WEBHOOK_RE.match((url or "").strip()))


def webhook_payload(text: str, username: str = "") -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("prázdná zpráva")
    if len(text) > MAX_MESSAGE:
        raise ValueError(f"zpráva je delší než {MAX_MESSAGE} znaků")
    body: dict = {"content": text, "allowed_mentions": {"parse": ["users"]}}  # no @everyone / role pings
    if username.strip():
        body["username"] = username.strip()[:80]
    return body


def send_webhook(url: str, text: str, username: str = "", opener=None, timeout: float = 6.0) -> tuple[bool, str]:
    """(ok, message for the user). Never raises."""
    if not valid_webhook(url):
        return False, "Neplatná adresa webhooku (čekám https://discord.com/api/webhooks/…)."
    try:
        body = webhook_payload(text, username)
    except ValueError as exc:
        return False, str(exc).capitalize() + "."
    req = urllib.request.Request(url.strip(), json.dumps(body).encode("utf-8"),
                                 {"Content-Type": "application/json", "User-Agent": "UltimateOverlay/0.1"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 204)
        return (200 <= code < 300), ("Odesláno." if 200 <= code < 300 else f"Discord vrátil {code}.")
    except urllib.error.HTTPError as exc:
        hint = {401: "webhook je neplatný", 404: "webhook už neexistuje", 429: "příliš mnoho zpráv, zkus to za chvíli"}
        return False, f"Discord vrátil {exc.code} ({hint.get(exc.code, 'chyba')})."
    except Exception as exc:  # noqa: BLE001 - offline, DNS, timeout
        log.debug("Webhook selhal", exc_info=True)
        return False, f"Nepodařilo se odeslat ({type(exc).__name__})."


def find_window() -> int:  # pragma: no cover - Windows only
    """Handle of Discord's main window, 0 when Discord is not running (or sits only in the tray)."""
    import ctypes
    from ctypes import wintypes

    import psutil

    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").lower() in
            ("discord.exe", "discordptb.exe", "discordcanary.exe")}
    if not pids:
        return 0
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.GetWindowTextLengthW(hwnd) > 0 and user32.GetWindow(hwnd, 4) == 0:
            buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, buf, 64)
            if buf.value.startswith("Chrome_WidgetWin"):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    visible = [h for h in found if user32.IsWindowVisible(h)]
    return (visible or found or [0])[0]


def running() -> bool:  # pragma: no cover
    import psutil

    return any((p.info.get("name") or "").lower().startswith("discord") for p in psutil.process_iter(["name"]))


def focus(quick_switcher_keys: str = "ctrl+k") -> bool:  # pragma: no cover - drives another window
    """Bring Discord to the front and open the Quick Switcher. Call it from a user action in the overlay."""
    import ctypes
    import time

    from .hotkeys import send_keys

    hwnd = find_window()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)  # SW_RESTORE / SW_SHOW
    user32.SetForegroundWindow(hwnd)
    if quick_switcher_keys.strip():
        time.sleep(0.25)
        if user32.GetForegroundWindow() == hwnd:  # never type into some other window
            send_keys(quick_switcher_keys)
    return True
