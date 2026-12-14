"""Hardware alerts forwarded to the phone through the local voice agent (Jarvis `POST /api/notify`).

Pure decisions (`select`, `payload`, `allowed_url`) are tested; `send` takes an injectable opener; `send_async` runs it
in a short-lived thread so the sensor thread never waits for the network.
"""
from __future__ import annotations

import json
import logging
import threading
import urllib.request
from typing import Any, Callable

log = logging.getLogger(__name__)

TITLE_MAX, BODY_MAX = 80, 300
TITLES = {"crit": "Hardware: kritický stav", "warn": "Hardware: pozor"}


def allowed_url(url: str) -> bool:
    """Loopback only: alert texts must never leave the PC from here."""
    return url.startswith(("http://127.0.0.1", "http://localhost"))


_NOT_TEMP_KEYS = ("ram",)                       # how full the memory is
_NOT_TEMP_SUFFIXES = (".vram", ".power")        # VRAM fill, power draw


def is_temperature(key: str) -> bool:
    """Temperature alerts (CPU / GPU / hotspot / disks / board, fan stopped while hot, thermal throttling) – not how
    full RAM / VRAM is and not the power draw (4. 12. 2026: the user wants only critical temperatures in Jarvis)."""
    key = str(key or "")
    return key not in _NOT_TEMP_KEYS and not key.endswith(_NOT_TEMP_SUFFIXES)


def select(events: list[dict], phone_level: str, temps_only: bool = True) -> list[dict]:
    """Events worth sending: new or reminded alerts at or above `phone_level` ("crit" | "warn"); with `temps_only`
    only temperature alerts."""
    wanted = {"crit"} if phone_level == "crit" else {"crit", "warn"}
    return [e for e in events if e.get("kind") in ("raised", "reminder") and e.get("level") in wanted
            and (not temps_only or is_temperature(e.get("key", "")))]


def payload(events: list[dict]) -> dict[str, Any] | None:
    """Body of the notification for already selected events (None when there are none)."""
    if not events:
        return None
    level = "crit" if any(e.get("level") == "crit" for e in events) else "warn"
    texts: list[str] = []
    for e in sorted(events, key=lambda e: e.get("level") != "crit"):  # critical first, then in the given order
        text = str(e.get("text") or "").strip()
        if text and text not in texts:
            texts.append(text)
    body = "; ".join(texts)
    if len(body) > BODY_MAX:
        body = body[:BODY_MAX - 1].rstrip() + "…"
    return {"title": TITLES[level][:TITLE_MAX], "body": body, "level": level, "source": "overlay"}


def send(url: str, data: dict[str, Any], opener: Callable[..., Any] | None = None, timeout: float = 3.0) -> bool:
    """POST the notification; False (and a debug log) on any failure – Jarvis need not be running."""
    if not allowed_url(url):
        return False
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/notify", data=json.dumps(data).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            resp.read()
        return True
    except Exception:  # noqa: BLE001
        log.debug("Odeslání upozornění Jarvisovi selhalo", exc_info=True)
        return False


def notify_events(events: list[dict], url: str, phone_level: str, opener: Callable[..., Any] | None = None,
                  spawn: Callable[[Callable[[], Any]], Any] | None = None, temps_only: bool = True) -> bool:
    """Decide and send (in its own thread unless `spawn` says otherwise). True when something was dispatched."""
    data = payload(select(events, phone_level, temps_only))
    if data is None or not allowed_url(url):
        return False
    job = lambda: send(url, data, opener)  # noqa: E731
    if spawn is not None:
        spawn(job)
    else:  # pragma: no cover - thread
        threading.Thread(target=job, name="phone", daemon=True).start()
    return True
