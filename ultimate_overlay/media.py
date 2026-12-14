"""Now playing + transport control through Windows' System Media Transport Controls, and master volume.

SMTC is what the keyboard media keys talk to: YouTube in a browser, Spotify, VLC… all register a session.
WinRT calls are async, so the controller owns an asyncio loop on a background thread.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import threading
from typing import Any

from .i18n import t

log = logging.getLogger(__name__)

_APP_NAMES = {
    "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "308046b0af4a39cb": "Firefox", "brave": "Brave",
    "opera": "Opera", "vivaldi": "Vivaldi", "spotify": "Spotify", "vlc": "VLC", "discord": "Discord",
    "zunemusic": "Media Player", "zunevideo": "", "foobar2000": "foobar2000", "tidal": "TIDAL",
    "applemusic": "Apple Music", "itunes": "iTunes", "mpc-hc64": "MPC-HC", "mpv": "mpv", "steam": "Steam",
}
EMPTY = {"available": False, "app": "", "title": "", "artist": "", "playing": False, "position": 0.0,
         "duration": 0.0, "can_next": False, "can_prev": False, "thumb": None}


def app_name(app_id: str) -> str:
    """'chrome.exe' / 'Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic' -> a short readable name."""
    raw = (app_id or "").strip()
    low = raw.lower()
    for key, name in _APP_NAMES.items():
        if key in low:
            return name or t("media.app.movies_tv")
    base = raw.split("!")[0].split("\\")[-1]
    if base.lower().endswith(".exe"):
        base = base[:-4]
    head, _, tail = base.rpartition("_")
    if head and len(tail) == 13 and tail.isalnum():  # packaged app: [Publisher.]App_<13-char publisher hash>
        base = head.split(".")[-1]
    return base[:24] or t("media.app.player")


def pick_session(sessions: list[Any], current: Any, playing_status: Any) -> Any:
    """Prefer a session that is playing (a paused Spotify must not hide a playing YouTube tab)."""
    for s in sessions:
        try:
            if s.get_playback_info().playback_status == playing_status:
                return s
        except Exception:  # noqa: BLE001
            continue
    return current or (sessions[0] if sessions else None)


class MediaController:
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="media", daemon=True)
        self._mgr: Any = None
        self._thumb_key: tuple | None = None
        self._thumb: str | None = None
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _call(self, coro: Any, timeout: float = 3.0) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _manager(self) -> Any:
        if self._mgr is None:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

            self._mgr = await Manager.request_async()
        return self._mgr

    async def _session(self) -> Any:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

        mgr = await self._manager()
        return pick_session(list(mgr.get_sessions()), mgr.get_current_session(), Status.PLAYING)

    async def _read_thumb(self, ref: Any) -> str | None:
        from winrt.windows.storage.streams import Buffer, InputStreamOptions

        stream = await ref.open_read_async()
        size = int(stream.size)
        if size <= 0 or size > 4 * 1024 * 1024:
            return None
        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        data = bytes(memoryview(buf))[:int(buf.length)]
        mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
        return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")

    async def _snapshot(self) -> dict:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

        s = await self._session()
        if s is None:
            return dict(EMPTY)
        info = s.get_playback_info()
        props = await s.try_get_media_properties_async()
        tl = s.get_timeline_properties()
        out = dict(EMPTY, available=True, app=app_name(s.source_app_user_model_id),
                   title=props.title or "", artist=props.artist or "",
                   playing=info.playback_status == Status.PLAYING,
                   can_next=bool(info.controls.is_next_enabled), can_prev=bool(info.controls.is_previous_enabled))
        try:
            start, end = tl.start_time.total_seconds(), tl.end_time.total_seconds()
            pos = tl.position.total_seconds()
            if out["playing"] and tl.last_updated_time is not None:  # the position is only reported on changes
                import datetime as dt

                age = (dt.datetime.now(dt.timezone.utc) - tl.last_updated_time).total_seconds()
                if 0 < age < 6 * 3600:
                    pos += age * float(info.playback_rate or 1.0)
            out["duration"] = max(0.0, end - start)
            out["position"] = max(0.0, min(pos - start, out["duration"] or pos))
        except Exception:  # noqa: BLE001 - some players report no timeline
            pass
        key = (s.source_app_user_model_id, out["title"], out["artist"])
        if key != self._thumb_key:
            self._thumb_key, self._thumb = key, None
            if props.thumbnail is not None:
                try:
                    self._thumb = await self._read_thumb(props.thumbnail)
                except Exception:  # noqa: BLE001
                    log.debug("Could not load the thumbnail", exc_info=True)
        out["thumb"] = self._thumb
        return out

    async def _command(self, name: str) -> bool:
        s = await self._session()
        if s is None:
            return False
        if name == "play_pause":
            return bool(await s.try_toggle_play_pause_async())
        if name == "next":
            return bool(await s.try_skip_next_async())
        if name == "prev":
            return bool(await s.try_skip_previous_async())
        if name == "pause":
            return bool(await s.try_pause_async())
        raise ValueError(name)

    # ---- public, thread-safe ----
    def snapshot(self) -> dict:
        try:
            return self._call(self._snapshot())
        except Exception:  # noqa: BLE001
            log.debug("Could not read the playback state", exc_info=True)
            self._mgr = None
            return dict(EMPTY)

    def command(self, name: str) -> bool:
        """play_pause | next | prev. Falls back to the keyboard media key when no session takes it."""
        try:
            if self._call(self._command(name)):
                return True
        except Exception:  # noqa: BLE001
            log.debug("Command %s via SMTC failed", name, exc_info=True)
        from .hotkeys import VK_MEDIA, send_media_key

        if name in VK_MEDIA:
            send_media_key(name)
            return True
        return False


def _endpoint() -> Any:
    import comtypes

    comtypes.CoInitialize()  # per calling thread; harmless when already initialised
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> dict:
    try:
        ep = _endpoint()
        return {"level": round(float(ep.GetMasterVolumeLevelScalar()) * 100), "muted": bool(ep.GetMute())}
    except Exception:  # noqa: BLE001
        log.debug("Could not read the volume", exc_info=True)
        return {"level": None, "muted": False}


def set_volume(level: float | None = None, muted: bool | None = None) -> dict:
    try:
        ep = _endpoint()
        if level is not None:
            ep.SetMasterVolumeLevelScalar(max(0.0, min(1.0, float(level) / 100.0)), None)
        if muted is not None:
            ep.SetMute(1 if muted else 0, None)
    except Exception:  # noqa: BLE001
        log.debug("Could not set the volume", exc_info=True)
    return get_volume()
