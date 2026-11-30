"""Pure logic: hotkeys, config, geometry, media helpers, Discord webhooks, Jarvis status. No GUI, no network."""
import io
import json
import urllib.error
from types import SimpleNamespace

import pytest

from ultimate_overlay import config as cfgmod
from ultimate_overlay import discord
from ultimate_overlay.app import geometry, jarvis_status
from ultimate_overlay.hotkeys import (MOD_ALT, MOD_CONTROL, MOD_SHIFT, hotkey_label, key_sequence,
                                      parse_hotkey)
from ultimate_overlay.media import app_name, pick_session


# --- hotkeys ---------------------------------------------------------------------------------------

def test_parse_hotkey_letters_function_keys_and_symbols():
    assert parse_hotkey("ctrl+alt+o") == (MOD_CONTROL | MOD_ALT, ord("O"))
    assert parse_hotkey("Shift + F13") == (MOD_SHIFT, 0x70 + 12)
    assert parse_hotkey("ctrl+`") == (MOD_CONTROL, 0xC0)
    assert parse_hotkey("alt+num5") == (MOD_ALT, 0x65)


@pytest.mark.parametrize("bad", ["o", "ctrl+", "ctrl+a+b", "ctrl+nonsense", "", "ctrl+f99"])
def test_parse_hotkey_rejects_bad_specs(bad):
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_key_sequence_holds_modifiers_around_the_key():
    seq = key_sequence("ctrl+shift+m")
    assert seq == [(0x11, True), (0x10, True), (ord("M"), True), (ord("M"), False), (0x10, False), (0x11, False)]
    assert key_sequence("f8") == [(0x77, True), (0x77, False)]  # a bare key is fine for sending


def test_hotkey_label():
    assert hotkey_label("ctrl+alt+o") == "Ctrl+Alt+O"
    assert hotkey_label("shift+f13") == "Shift+F13"


# --- config ----------------------------------------------------------------------------------------

def test_config_defaults_and_local_override(tmp_path):
    main = tmp_path / "config.toml"
    main.write_text('[hotkeys]\ntoggle = "ctrl+alt+u"\n[sensors]\ninterval_ms = 50\n', encoding="utf-8")
    (tmp_path / "config.local.toml").write_text(
        '[discord.webhooks]\ngeneral = "https://discord.com/api/webhooks/1/abc"\n', encoding="utf-8")
    cfg = cfgmod.load(main)
    assert cfg.hotkeys.toggle == "ctrl+alt+u"
    assert cfg.sensors.interval_ms == 250  # clamped: never hammer the sensors
    assert cfg.discord.webhooks == {"general": "https://discord.com/api/webhooks/1/abc"}
    assert cfg.window.side == "right"


def test_config_rejects_unknown_keys_and_bad_side(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[window]\nwidht = 300\n", encoding="utf-8")
    with pytest.raises(ValueError, match="window.widht"):
        cfgmod.load(p)
    p.write_text('[window]\nside = "top"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        cfgmod.load(p)


def test_default_toggle_hotkey_is_ctrl_shift_o():
    assert parse_hotkey(cfgmod.Config().hotkeys.toggle) == (MOD_CONTROL | MOD_SHIFT, ord("O"))


def test_shipped_config_loads():
    assert cfgmod.load(cfgmod.ROOT / "config.toml", local=cfgmod.ROOT / "does-not-exist.toml").hotkeys.toggle


# --- window geometry -------------------------------------------------------------------------------

def test_geometry_docks_to_the_chosen_side():
    area = (0, 0, 2560, 1400)
    assert geometry(area, 460, "right", 12) == (2560 - 12 - 460, 12, 460, 1400 - 24)
    assert geometry(area, 460, "left", 12) == (12, 12, 460, 1400 - 24)
    assert geometry((0, 0, 400, 300), 460, "right", 12)[2] == 376  # never wider than the screen


# --- media -----------------------------------------------------------------------------------------

def test_app_name():
    assert app_name("chrome.exe") == "Chrome"
    assert app_name("Spotify.exe") == "Spotify"
    assert app_name("308046B0AF4A39CB") == "Firefox"
    assert app_name("Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic") == "Media Player"
    assert app_name("C:\\Tools\\MyPlayer.exe") == "MyPlayer"
    assert app_name("Claude_pzs8sxrjxfjjc") == "Claude"
    assert app_name("Contoso.Player_8wekyb3d8bbwe!App") == "Player"
    assert app_name("my_player.exe") == "my_player"
    assert app_name("") == "Přehrávač"


def test_pick_session_prefers_the_one_that_is_playing():
    def sess(status):
        return SimpleNamespace(get_playback_info=lambda: SimpleNamespace(playback_status=status))

    paused, playing = sess("paused"), sess("playing")
    assert pick_session([paused, playing], paused, "playing") is playing
    assert pick_session([paused], paused, "playing") is paused
    assert pick_session([], None, "playing") is None


# --- discord ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("url,ok", [
    ("https://discord.com/api/webhooks/123456/AbC-dEf_123", True),
    ("https://discordapp.com/api/webhooks/123456/token", True),
    ("https://ptb.discord.com/api/v10/webhooks/1/t", True),
    ("http://discord.com/api/webhooks/1/t", False),
    ("https://discord.com.evil.example/api/webhooks/1/t", False),
    ("https://evil.example/?x=https://discord.com/api/webhooks/1/t", False),
    ("https://discord.com/api/webhooks/1/t?wait=true", False),
    ("", False),
])
def test_valid_webhook(url, ok):
    assert discord.valid_webhook(url) is ok


def test_webhook_payload_blocks_mass_pings_and_checks_length():
    body = discord.webhook_payload("  ahoj @everyone  ", "Miky")
    assert body == {"content": "ahoj @everyone", "allowed_mentions": {"parse": ["users"]}, "username": "Miky"}
    with pytest.raises(ValueError):
        discord.webhook_payload("   ")
    with pytest.raises(ValueError):
        discord.webhook_payload("x" * 2001)


def test_send_webhook_posts_json_and_reports_errors():
    seen = {}

    class Resp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        seen["url"], seen["body"] = req.full_url, json.loads(req.data)
        return Resp()

    ok, msg = discord.send_webhook("https://discord.com/api/webhooks/1/t", "gg", opener=opener)
    assert ok and msg == "Odesláno." and seen["body"]["content"] == "gg"

    def gone(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b""))

    ok, msg = discord.send_webhook("https://discord.com/api/webhooks/1/t", "gg", opener=gone)
    assert not ok and "404" in msg

    called = []
    ok, msg = discord.send_webhook("https://evil.example/hook", "gg", opener=lambda *a, **k: called.append(1))
    assert not ok and called == []  # a foreign URL is never contacted


# --- jarvis ----------------------------------------------------------------------------------------

def test_jarvis_status_parses_and_survives_failures():
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"mode": "full", "llm_ok": True, "vision_loaded": True, "switching": False}).encode()

    st = jarvis_status("http://127.0.0.1:8765", opener=lambda url, timeout: Resp())
    assert st == {"running": True, "mode": "full", "llm_ok": True, "vision": True, "switching": False}

    def boom(url, timeout):
        raise OSError("refused")

    assert jarvis_status("http://127.0.0.1:8765", opener=boom) == {"running": False}
    called = []
    assert jarvis_status("http://example.com", opener=lambda *a, **k: called.append(1)) == {"running": False}
    assert called == []  # only the local agent is ever asked
