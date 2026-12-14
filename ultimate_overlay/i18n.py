"""Localization: flat JSON dictionaries in `locales/<lang>.json` (English is the source of truth and the default).

`load(lang)` picks the active language ("en", "cs", any other file in `locales/`, or "auto" = the Windows UI
language); `t(key, **params)` looks a key up there, formats `{param}` placeholders and falls back to English when the
key is missing. Logs are never localized. Adding a language = adding `locales/<code>.json`.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
DEFAULT = "en"
LANG_NAMES = {"en": "English", "cs": "Čeština"}  # shown in the switch ("auto" is added by the UI)
_PRIMARY_LANG_ID = {0x05: "cs"}  # Windows primary language id -> locale code; anything else = English
_LOCK = threading.Lock()
_cache: dict[str, dict[str, str]] = {}
_warned: set[str] = set()
_active = DEFAULT
_strings: dict[str, str] = {}


def available() -> list[str]:
    """Language codes that have a dictionary file (English first)."""
    codes = sorted(p.stem for p in LOCALES_DIR.glob("*.json"))
    return [DEFAULT] + [c for c in codes if c != DEFAULT]


def choices() -> list[str]:
    """Values accepted by [ui] language and by the switch in the overlay: every locale file plus "auto"."""
    return available() + ["auto"]


def _read(lang: str) -> dict[str, str]:
    if lang in _cache:
        return _cache[lang]
    data: dict[str, str] = {}
    try:
        raw = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = {str(k): str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        log.warning("Could not read the locale file for %r", lang)
    _cache[lang] = data
    return data


def system_language() -> str:
    """UI language of Windows as a locale code ("cs" when Czech, else "en")."""
    try:
        import ctypes

        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - not Windows / no ctypes.windll
        return DEFAULT
    return _PRIMARY_LANG_ID.get(lang_id & 0x3FF, DEFAULT)


def resolve(lang: Any) -> str:
    """The locale code to use for a configured value: "auto" asks Windows, an unknown value gives English."""
    value = str(lang or DEFAULT).strip().lower()
    if value == "auto":
        value = system_language()
    return value if value in available() else DEFAULT


def load(lang: Any = DEFAULT) -> str:
    """Make `lang` the active language; returns the code actually used."""
    global _active, _strings
    code = resolve(lang)
    with _LOCK:
        _active = code
        _strings = _read(code)
    return code


def language() -> str:
    return _active


def t(key: str, **params: Any) -> str:
    """Text for `key` in the active language (English fallback; the bare key when it exists nowhere)."""
    text = _strings.get(key)
    if text is None:
        text = _read(DEFAULT).get(key)
        if _active != DEFAULT and key not in _warned:
            _warned.add(key)
            log.debug("Missing translation %r for %r", key, _active)
        if text is None:
            if key not in _warned:
                _warned.add(key)
                log.debug("Unknown text key %r", key)
            text = key
    if params:
        try:
            return text.format(**params)
        except (KeyError, IndexError, ValueError):
            log.debug("Bad parameters for text key %r", key)
    return text


def dictionary() -> dict[str, str]:
    """The active language only (the page asks for `fallback()` lazily, on its first missing key)."""
    return dict(_strings)


def fallback() -> dict[str, str]:
    """English dictionary: loaded only when something needs it (a missing key in another language)."""
    return dict(_read(DEFAULT))


PARAM_RE = re.compile(r"\{(\w+)\}")
